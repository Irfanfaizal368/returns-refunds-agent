import os
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
from fastapi.testclient import TestClient

from api import create_app
from ledger import Conflict, Ledger, Missing
from stripe_test import ProviderError, StripeFixture, StripeTest


class StripeFlowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name + "/ledger.db"
        self.calls = []
        self.status = "pending"
        self.timeout = None
        self.provider = StripeTest(
            "rk_test_" + secrets.token_hex(16), httpx.MockTransport(self.stripe)
        )
        self.store = Ledger(self.path, self.provider)
        _, self.case = self.store.request("desk", "A110", "damaged", "rules", 750)

    def stripe(self, request):
        self.assertEqual(request.url.host, "api.stripe.com")
        path = request.url.path
        form = parse_qs(request.content.decode())
        self.calls.append(
            (request.method, path, request.headers.get("Idempotency-Key"))
        )
        if self.timeout == path:
            self.timeout = None
            raise httpx.ReadTimeout("Lost reply")
        refund = {
            "id": "re_case",
            "object": "refund",
            "metadata": {"relay_case": self.case},
            "amount": 750,
            "payment_intent": "pi_case",
            "currency": "usd",
            "status": self.status,
        }
        event = {
            "livemode": False,
            "id": "evt_case",
            "type": "refund.updated",
            "data": {"object": refund},
        }
        if path == "/v1/payment_intents":
            self.assertEqual(request.headers["Stripe-Version"], "2026-11-18.endive")
            self.assertNotIn("payment_method_types[]", form)
            self.assertEqual(form["automatic_payment_methods[enabled]"], ["true"])
            self.assertEqual(
                form["automatic_payment_methods[allow_redirects]"], ["never"]
            )
            self.assertEqual(form["payment_method"], ["pm_card_pendingRefund"])
            self.assertEqual(form["amount"], ["2400"])
            self.assertEqual(form["confirm"], ["true"])
            data = dict(
                id="pi_case",
                livemode=False,
                status="succeeded",
                currency="usd",
                amount_received=2400,
            )
        elif path == "/v1/refunds" and request.method == "GET":
            data = {"data": [], "has_more": False}
        elif path == "/v1/refunds":
            self.assertEqual(form["payment_intent"], ["pi_case"])
            self.assertEqual(form["metadata[relay_case]"], [self.case])
            self.assertEqual(form["amount"], ["750"])
            data = refund
        elif path == "/v1/events":
            self.assertIn("refund.updated", request.url.params.get_list("types[]"))
            if "starting_after" not in request.url.params:
                other = {
                    **event,
                    "id": "evt_other",
                    "data": {"object": {"id": "re_other"}},
                }
                data = {"data": [other], "has_more": True}
            else:
                self.assertEqual(request.url.params["starting_after"], "evt_other")
                data = {"data": [event], "has_more": False}
        else:
            self.assertEqual(path, "/v1/events/evt_case")
            data = event
        return httpx.Response(200, json=data)

    def approve(self):
        self.store.review("desk", self.case, "approve", "Sam")

    def test_only_approved_cases_can_submit(self):
        with self.assertRaises(Conflict):
            self.store.process("desk", self.case)
        self.store.review("desk", self.case, "reject", "Sam")
        with self.assertRaises(Conflict):
            self.store.process("desk", self.case)
        with self.assertRaises(Conflict):
            self.store.notification("desk", self.case)
        self.assertEqual(self.calls, [])

    def test_pending_then_event_then_duplicate_after_restart(self):
        self.approve()
        for _ in range(2):
            self.assertEqual(
                self.store.process("desk", self.case), "awaiting_confirmation"
            )
        self.assertEqual(len(self.calls), 2)
        with self.assertRaises(Missing):
            self.store.notification("other", self.case)
        self.assertEqual(
            self.store.notification("desk", self.case), "awaiting_confirmation"
        )
        self.assertIsNone(self.store.cases("desk")[0]["ref"])
        self.status = "succeeded"
        self.assertEqual(self.store.notification("desk", self.case), "refunded")
        reopened = Ledger(self.path, self.provider)
        self.assertEqual(reopened.notification("desk", self.case), "duplicate_ignored")
        self.assertEqual(reopened.process("desk", self.case), "refunded")
        self.assertEqual(self.calls[-1][1], "/v1/events/evt_case")
        self.assertEqual(sum(method == "POST" for method, *_ in self.calls), 2)
        self.assertEqual(reopened.cases("desk")[0]["duplicates"], 1)
        with reopened.connection() as db:
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT ref,amount FROM receipts")],
                [("re_case", 750)],
            )

    def test_legacy_charge_notification_checks_actual_refund_before_confirming(self):
        self.approve()
        self.store.process("desk", self.case)
        charge = {
            "type": "charge.refunded",
            "id": "evt_legacy",
            "livemode": False,
            "data": {"object": {"object": "charge", "payment_intent": "pi_case"}},
        }
        page = {"data": [charge], "has_more": False}
        refund = self.stripe(
            httpx.Request("GET", "https://api.stripe.com/v1/events/evt_case")
        ).json()["data"]["object"]

        def legacy(path, **kwargs):
            return {
                "events": page,
                "events/evt_legacy": charge,
                "refunds/re_case": refund,
            }[path]

        with patch.object(self.provider, "call", side_effect=legacy):
            self.assertEqual(
                self.store.notification("desk", self.case), "awaiting_confirmation"
            )
            refund["status"] = "succeeded"
            self.assertEqual(self.store.notification("desk", self.case), "refunded")
            self.assertEqual(
                self.store.notification("desk", self.case), "duplicate_ignored"
            )

    def test_cached_500_reconciles_without_reposting(self):
        self.approve()

        def cached_error(request):
            if request.url.path != "/v1/refunds":
                return self.stripe(request)
            if request.method == "POST":
                return httpx.Response(500)
            self.assertEqual(request.url.params["payment_intent"], "pi_case")
            refund = self.stripe(
                httpx.Request("GET", "https://api.stripe.com/v1/events/evt_case")
            ).json()["data"]["object"]
            return httpx.Response(200, json={"data": [refund], "has_more": False})

        self.provider.transport = httpx.MockTransport(cached_error)
        with self.assertRaises(ProviderError):
            self.store.process("desk", self.case)
        self.status = "succeeded"
        self.assertEqual(self.store.notification("desk", self.case), "refunded")
        self.assertEqual(self.store.cases("desk")[0]["ref"], "re_case")

    def test_lost_responses_reuse_distinct_keys_across_restarts(self):
        self.approve()
        for path in ["/v1/payment_intents", "/v1/refunds"]:
            self.timeout = path
            with self.assertRaises(ProviderError):
                Ledger(self.path, self.provider).process("desk", self.case)
        self.store.process("desk", self.case)
        keys = [key for method, _, key in self.calls if method == "POST"]
        self.assertEqual(
            keys, [f"relay:payment:{self.case}"] * 2 + [f"relay:refund:{self.case}"] * 2
        )

    def test_expired_attempt_does_not_post(self):
        self.approve()
        self.timeout = "/v1/refunds"
        with patch("ledger.time.time", return_value=100):
            with self.assertRaises(ProviderError):
                self.store.process("desk", self.case)
        with self.assertRaises(Conflict):
            self.store.process("desk", self.case)
        self.assertEqual(sum(method == "POST" for method, *_ in self.calls), 2)

    def test_concurrent_notifications_commit_once(self):
        self.approve()
        self.store.process("desk", self.case)
        self.status = "succeeded"
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(
                pool.map(
                    lambda _: self.store.notification("desk", self.case), range(16)
                )
            )
        self.assertEqual(results.count("refunded"), 1)
        self.assertEqual(results.count("duplicate_ignored"), 15)
        row = self.store.cases("desk")[0]
        self.assertEqual(row["duplicates"], 15)
        self.assertEqual([e["kind"] for e in row["events"]].count("stripe_refunded"), 1)

    def test_failure_creates_no_receipt(self):
        self.approve()
        self.store.process("desk", self.case)
        self.status = "failed"
        self.assertEqual(self.store.notification("desk", self.case), "declined")
        self.assertEqual(
            self.store.notification("desk", self.case), "duplicate_ignored"
        )
        self.assertIsNone(self.store.cases("desk")[0]["ref"])

    def test_no_live_keys_or_silent_switch_to_fixture(self):
        with self.assertRaises(ValueError):
            StripeTest("sk_live_" + secrets.token_hex(16))
        self.approve()
        with self.assertRaises(Conflict):
            Ledger(self.path).process("desk", self.case)

    def test_mismatched_event_cannot_confirm_refund(self):
        self.approve()
        self.store.process("desk", self.case)
        self.status = "succeeded"
        event = self.stripe(
            httpx.Request("GET", "https://api.stripe.com/v1/events/evt_case")
        ).json()
        for change in [
            {"amount": 751},
            {"currency": "cad"},
            {"metadata": {}},
            {"payment_intent": "pi_other"},
            {"id": "re_other"},
        ]:
            bad = {**event, "data": {"object": {**event["data"]["object"], **change}}}
            with (
                patch.object(self.provider, "notification", return_value=bad),
                self.assertRaises(ProviderError),
            ):
                self.store.notification("desk", self.case)
        with (
            patch.object(
                self.provider, "notification", return_value={**event, "livemode": True}
            ),
            self.assertRaises(ProviderError),
        ):
            self.store.notification("desk", self.case)
        self.assertIsNone(self.store.cases("desk")[0]["ref"])

    def test_browser_api_offline(self):
        with patch.dict(os.environ, RETURNS_DB=self.path, RELAY_STRIPE_TEST_KEY=""):
            app = create_app()
        with TestClient(app, headers={"X-Workspace": "b" * 64}) as client:
            self.assertEqual(client.get("/health").json()["a110"], StripeFixture.mode)
            result = client.post("/api/intake", json={"message": "Refund A110"}).json()
            base = "/api/cases/" + result["case_id"]
            client.post(
                base + "/review", json={"decision": "approve", "reviewer": "Sam"}
            ).raise_for_status()
            self.assertEqual(client.post(base + "/notification").status_code, 409)
            self.assertEqual(
                client.post(base + "/process").json()["status"], "awaiting_confirmation"
            )
            for expected in ("refunded", "duplicate_ignored"):
                self.assertEqual(
                    client.post(base + "/notification").json()["status"], expected
                )
            case = client.get("/api/cases").json()[0]
            self.assertEqual(case["duplicates"], 1)
            self.assertEqual(case["ref"], case["refund_id"])
