import unittest

from order_lookup import find_order


class OrderLookupTests(unittest.TestCase):
    def test_returns_the_requested_order(self):
        orders = {
            "A101": {"days_since_delivery": 10},
            "A102": {"days_since_delivery": 31},
        }
        self.assertEqual(find_order("A102", orders), {"days_since_delivery": 31})

    def test_unknown_order_returns_none(self):
        orders = {"A101": {"days_since_delivery": 10}}
        self.assertIsNone(find_order("A999", orders))

    def test_empty_order_list_returns_none(self):
        self.assertIsNone(find_order("A101", {}))
