import unittest

from refund_policy import within_return_window


class ReturnWindowTests(unittest.TestCase):
    def test_before_delivery(self):
        self.assertFalse(within_return_window(-1))

    def test_delivery_day(self):
        self.assertTrue(within_return_window(0))

    def test_last_eligible_day(self):
        self.assertTrue(within_return_window(30))

    def test_first_late_day(self):
        self.assertFalse(within_return_window(31))
