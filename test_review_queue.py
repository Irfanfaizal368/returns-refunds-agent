import unittest

from review_queue import build_review_queue


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.orders = {
            "A101": {"days_since_delivery": 10},
            "A102": {"days_since_delivery": 31},
            "A103": {"days_since_delivery": 30},
            "A104": {},
        }

    def test_only_requested_eligible_orders_appear(self):
        ids = ["A102", "A999", "A101", "A104"]
        self.assertEqual(build_review_queue(ids, self.orders), ["A101"])

    def test_duplicates_keep_first_request_order(self):
        ids = ["A103", "A101", "A103"]
        self.assertEqual(build_review_queue(ids, self.orders), ["A103", "A101"])

    def test_no_requests_means_empty_queue(self):
        self.assertEqual(build_review_queue([], self.orders), [])
