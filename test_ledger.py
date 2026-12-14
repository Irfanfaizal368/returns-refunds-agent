import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from catalog import lookup
from ledger import Conflict, Ledger, Missing


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.db"
        self.store = Ledger(self.path)

    def request(self, order="A101", amount=None):
        return self.store.request("shop", order, "damaged", "rules", amount)

    def approve(self, order="A101", amount=None):
        _, key = self.request(order, amount)
        self.store.review("shop", key, "approve", "Sam")
        return key

    def test_reopen_and_replay(self):
        key = self.approve()
        reopened = Ledger(self.path)
        self.assertEqual(reopened.process("shop", key), "refunded")
        self.assertEqual(self.request(), ("existing_case", key))
        self.assertEqual(self.store.process("shop", key), "refunded")
        (case,) = reopened.cases("shop")
        self.assertTrue(case["ref"].startswith("sim_"))
        self.assertEqual(case["reviewer"], "Sam")
        self.assertEqual(
            [e["kind"] for e in case["events"]],
            ["requested", "approved", "submitted", "refunded"],
        )

    def test_eligibility_and_balance(self):
        for order, expected in [
            ("A102", "outside_return_window"),
            ("A104", "check_delivery_date"),
            ("A105", "already_refunded"),
            ("A999", "order_not_found"),
        ]:
            self.assertEqual(self.request(order), (expected, None))
        for amount in (True, -1, 0, 5001, 12.5):
            self.assertEqual(self.request("A109", amount), ("invalid_amount", None))
        key = self.approve("A109", 1250)
        self.assertEqual(self.request("A109", 5000), ("existing_case", key))
        self.store.process("shop", key)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT amount FROM receipts").fetchone()[0], 1250
            )

    def test_rejected_and_pending_cannot_pay(self):
        _, key = self.request()
        with self.assertRaises(Conflict):
            self.store.process("shop", key)
        self.store.review("shop", key, "reject", "Sam")
        with self.assertRaises(Conflict):
            self.store.process("shop", key)
        with self.assertRaises(Conflict):
            self.store.review("shop", key, "approve", "Lee")
        self.assertIsNone(self.store.cases("shop")[0]["ref"])

    def test_workspace_isolation(self):
        _, key = self.request()
        self.assertEqual(self.store.cases("other"), [])
        with self.assertRaises(Missing):
            self.store.review("other", key, "approve", "Lee")
        with self.assertRaises(Missing):
            self.store.process("other", key)

    def test_decline_never_creates_receipt(self):
        key = self.approve("A107")
        self.assertEqual(self.store.process("shop", key), "declined")
        with self.assertRaises(Conflict):
            self.store.process("shop", key)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM receipts").fetchone()[0], 0
            )

    def test_timeout_after_commit(self):
        key = self.approve("A108")
        self.assertEqual(self.store.process("shop", key), "timeout")
        self.assertIsNone(self.store.cases("shop")[0]["ref"])
        self.assertEqual(Ledger(self.path).process("shop", key), "refunded")
        (case,) = self.store.cases("shop")
        self.assertEqual(case["events"][-1]["kind"], "reconciled")
        self.assertEqual(sum(e["kind"] == "submitted" for e in case["events"]), 1)

    def test_changed_charge_blocks_execution(self):
        key = self.approve()
        with patch("ledger.lookup", return_value={**lookup("A101"), "paid_cents": 5}):
            with self.assertRaises(Conflict):
                self.store.process("shop", key)

    def test_concurrent_requests_reviews_and_retries(self):
        def vote(_):
            try:
                return self.store.review("shop", key, "approve", "Sam")
            except Conflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = {key for _, key in pool.map(lambda _: self.request(), range(16))}
            (key,) = keys
            self.assertEqual(list(pool.map(vote, range(8))).count("approved"), 1)
            outcomes = list(
                pool.map(lambda _: self.store.process("shop", key), range(16))
            )
        self.assertEqual(outcomes, ["refunded"] * 16)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM receipts").fetchone()[0], 1
            )
        self.assertEqual(len(self.store.cases("shop")[0]["events"]), 4)
