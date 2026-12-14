import unittest

from human_review import record_review


class HumanReviewTests(unittest.TestCase):
    def test_valid_decisions(self):
        for action in ("approve", "reject"):
            with self.subTest(action=action):
                queue = ["A101", "A102"]
                reviews = {}
                record_review("A101", action, " Sam ", queue, reviews)
                self.assertEqual(reviews["A101"], {"decision": action, "reviewer": "Sam"})
                self.assertEqual(queue, ["A102"])

    def test_cannot_replace_first_decision(self):
        reviews = {}
        record_review("A101", "approve", "Sam", ["A101"], reviews)
        with self.assertRaises(ValueError):
            record_review("A101", "reject", "Lee", ["A101"], reviews)
        self.assertEqual(reviews["A101"], {"decision": "approve", "reviewer": "Sam"})

    def test_invalid_reviews_change_nothing(self):
        cases = [
            ("A999", "approve", "Sam"),
            ("A101", "maybe", "Sam"),
            ("A101", "reject", "  "),
            ("A101", "approve", None),
        ]
        for order_id, action, reviewer in cases:
            with self.subTest(order_id=order_id, action=action, reviewer=reviewer):
                queue = ["A101"]
                reviews = {}
                with self.assertRaises(ValueError):
                    record_review(order_id, action, reviewer, queue, reviews)
                self.assertEqual(queue, ["A101"])
                self.assertEqual(reviews, {})
