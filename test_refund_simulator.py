import unittest

from human_review import record_review
from refund_simulator import simulate_refund
from review_queue import build_review_queue


class RefundTests(unittest.TestCase):
    def setUp(self):
        self.orders = {"A101": {"days_since_delivery": 10, "paid_cents": 2500}}
        self.queue = build_review_queue(["A101"], self.orders)
        self.reviews = {}
        self.refunds = {}

    def simulate(self):
        return simulate_refund("A101", self.orders, self.reviews, self.refunds)

    def test_approved_only_once(self):
        record_review("A101", "approve", "Sam", self.queue, self.reviews)
        self.assertEqual(self.simulate(), "refund_simulated")
        self.assertEqual(self.simulate(), "already_refunded")
        self.assertEqual(self.refunds, {"A101": 2500})

    def test_pending_and_rejected(self):
        self.assertEqual(self.simulate(), "not_approved")
        record_review("A101", "reject", "Sam", self.queue, self.reviews)
        self.assertEqual(self.simulate(), "not_approved")
        self.assertEqual(self.refunds, {})

    def test_invalid_amounts(self):
        record_review("A101", "approve", "Sam", self.queue, self.reviews)
        for amount in (None, 0, -1, True, 2.5, "2500"):
            self.orders["A101"]["paid_cents"] = amount
            self.assertEqual(self.simulate(), "invalid_amount")
        self.assertEqual(self.refunds, {})

    def test_missing_and_late_orders(self):
        record_review("A101", "approve", "Sam", self.queue, self.reviews)
        self.orders["A101"]["days_since_delivery"] = 31
        self.assertEqual(self.simulate(), "outside_return_window")
        self.orders.clear()
        self.assertEqual(self.simulate(), "order_not_found")
        self.assertEqual(self.refunds, {})

    def test_approval_requires_reviewer(self):
        self.reviews["A101"] = {"decision": "approve", "reviewer": " "}
        self.assertEqual(self.simulate(), "not_approved")
        self.assertEqual(self.refunds, {})
