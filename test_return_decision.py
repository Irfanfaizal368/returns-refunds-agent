import unittest

from return_decision import assess_return


class ReturnDecisionTests(unittest.TestCase):
    def test_day_30_still_needs_human_approval(self):
        orders = {"A101": {"days_since_delivery": 30}}
        self.assertEqual(assess_return("A101", orders), "pending_human_approval")

    def test_day_31_is_too_late(self):
        orders = {"A102": {"days_since_delivery": 31}}
        self.assertEqual(assess_return("A102", orders), "outside_return_window")

    def test_unknown_order(self):
        self.assertEqual(assess_return("A999", {}), "order_not_found")

    def test_missing_delivery_date(self):
        self.assertEqual(assess_return("A101", {"A101": {}}), "check_delivery_date")

    def test_invalid_delivery_days(self):
        for days in (-1, None, "10", True, 1.5):
            with self.subTest(days=days):
                orders = {"A101": {"days_since_delivery": days}}
                self.assertEqual(assess_return("A101", orders), "check_delivery_date")
