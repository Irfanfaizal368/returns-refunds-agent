"""Stripe test-mode adapter and a deterministic alternative for public demos."""

import httpx


class ProviderError(Exception):
    pass


def require(condition):
    if not condition:
        raise ProviderError("Unexpected Stripe response")


class StripeTest:
    mode = "stripe_test"

    def __init__(self, key, transport=None):
        if not key.startswith(("sk_test_", "rk_test_")):
            raise ValueError("Only Stripe test keys are allowed")
        self.key = key
        self.transport = transport

    def call(self, path, *, data=None, token=None, params=None):
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Stripe-Version": "2026-11-18.endive",
        }
        if token:
            headers["Idempotency-Key"] = token
        try:
            with httpx.Client(
                base_url="https://api.stripe.com/v1/",
                transport=self.transport,
                timeout=8,
            ) as client:
                response = client.request(
                    "POST" if data else "GET",
                    path,
                    headers=headers,
                    data=data,
                    params=params,
                )
                result = response.raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            raise ProviderError("Cannot verify Stripe response") from None
        require(isinstance(result, dict))
        return result

    def payment(self, case):
        payment = self.call(
            "payment_intents",
            token=f"relay:payment:{case['id']}",
            data={
                "amount": case["paid"],
                "currency": "usd",
                "automatic_payment_methods[enabled]": "true",
                "automatic_payment_methods[allow_redirects]": "never",
                "payment_method": "pm_card_pendingRefund",
                "confirm": "true",
                "metadata[relay_case]": case["id"],
            },
        )
        require(
            payment.get("livemode") is False
            and payment.get("status") == "succeeded"
            and payment.get("amount_received") == case["paid"]
            and payment.get("currency") == "usd"
            and str(payment.get("id")).startswith("pi_")
        )
        return payment["id"]

    def refund(self, case, payment):
        refund = self.call(
            "refunds",
            token=f"relay:refund:{case['id']}",
            data={
                "amount": case["amount"],
                "payment_intent": payment,
                "metadata[relay_case]": case["id"],
            },
        )
        require(str(refund.get("id")).startswith("re_"))
        validate_refund(refund, case, payment)
        return refund["id"]

    def find_refund(self, case, payment):
        page = self.call("refunds", params={"payment_intent": payment, "limit": 2})
        records = page.get("data")
        # This test payment belongs to exactly one case. Ambiguity needs review.
        require(
            isinstance(records, list)
            and page.get("has_more") is False
            and len(records) <= 1
        )
        if not records:
            return None
        refund = records[0]
        require(isinstance(refund, dict) and str(refund.get("id")).startswith("re_"))
        validate_refund(refund, case, payment)
        return refund["id"]

    def matching_event(self, event, attempt):
        refund = event_refund(event)
        if event.get("type") == "charge.refunded":
            # Older sandboxes emit a charge snapshot, not a final refund status.
            if refund.get("payment_intent") != attempt["payment_id"]:
                return None
            refund = self.call("refunds/" + attempt["refund_id"])
            event = {**event, "data": {"object": refund}}
        if (
            refund.get("id") == attempt["refund_id"]
            and refund.get("status") in TERMINAL
        ):
            return event
        return None

    def notification(self, attempt, amount):
        if attempt["event_id"]:
            return self.matching_event(
                self.call("events/" + attempt["event_id"]), attempt
            )
        params = {
            "types[]": REFUND_EVENTS,
            "limit": 100,
            "created[gte]": attempt["started"] - 300,
        }
        for _ in range(5):
            page = self.call("events", params=params)
            events = page.get("data")
            require(isinstance(events, list))
            for event in events:
                match = self.matching_event(event, attempt)
                if match:
                    return match
            if page.get("has_more") is False:
                return None
            require(events and events[-1].get("id"))
            params["starting_after"] = events[-1]["id"]
        raise ProviderError("Event lookup limit reached")


REFUND_EVENTS = (
    "refund.updated",
    "refund.failed",
    "refund.created",
    "charge.refund.updated",
    "charge.refunded",
)
TERMINAL = ("succeeded", "failed", "canceled")


def event_refund(event):
    require(isinstance(event, dict) and isinstance(event.get("data"), dict))
    refund = event["data"].get("object")
    require(isinstance(refund, dict))
    return refund


def validate_refund(refund, case, payment):
    require(
        refund.get("object") == "refund"
        and refund.get("livemode", False) is False
        and refund.get("payment_intent") == payment
        and refund.get("amount") == case["amount"]
        and refund.get("currency") == "usd"
        and isinstance(refund.get("metadata"), dict)
        and refund["metadata"].get("relay_case") == case["id"]
    )


class StripeFixture:
    """No credentials or network. Deliver the delayed event on demand."""

    mode = "stripe_fixture"

    def payment(self, case):
        return "pi_demo_" + case["id"]

    def refund(self, case, payment):
        return "re_demo_" + case["id"]

    def find_refund(self, case, payment):
        return None

    def notification(self, attempt, amount):
        return {
            "id": "evt_demo_" + attempt["case_id"],
            "livemode": False,
            "type": "refund.updated",
            "data": {
                "object": {
                    "object": "refund",
                    "id": attempt["refund_id"],
                    "payment_intent": attempt["payment_id"],
                    "metadata": {"relay_case": attempt["case_id"]},
                    "amount": amount,
                    "currency": "usd",
                    "status": "succeeded",
                }
            },
        }
