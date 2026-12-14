"""One return per sample order per workspace. SQLite transactions serialize writers."""

import sqlite3
import time
import uuid
from contextlib import closing, contextmanager

from catalog import assess, lookup
from human_review import record_review
from refund_simulator import simulate_refund
from stripe_test import (
    REFUND_EVENTS,
    TERMINAL,
    StripeFixture,
    event_refund,
    require,
    validate_refund,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, order_id TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK(amount > 0), reason TEXT NOT NULL, source TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','refunded','declined')),
    reviewer TEXT, created INTEGER NOT NULL, item TEXT NOT NULL, days INTEGER NOT NULL,
    paid INTEGER NOT NULL, previous INTEGER NOT NULL,
    UNIQUE(workspace,order_id),
    CHECK((status='pending') = (reviewer IS NULL)),
    CHECK(amount <= paid - previous)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases ON DELETE CASCADE,
    kind TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_case ON events(case_id);
CREATE TABLE IF NOT EXISTS receipts (
    case_id TEXT PRIMARY KEY REFERENCES cases ON DELETE CASCADE,
    ref TEXT UNIQUE NOT NULL, amount INTEGER NOT NULL CHECK(amount > 0)
);
CREATE TABLE IF NOT EXISTS stripe_attempts (
    case_id TEXT PRIMARY KEY REFERENCES cases ON DELETE CASCADE,
    mode TEXT NOT NULL, started INTEGER, payment_id TEXT UNIQUE,
    refund_id TEXT UNIQUE, event_id TEXT UNIQUE, duplicates INTEGER NOT NULL DEFAULT 0
);
"""


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


class Ledger:
    def __init__(self, path, provider=None):
        self.path = path
        self.provider = provider or StripeFixture()
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @staticmethod
    def event(db, case_id, kind):
        db.execute(
            "INSERT INTO events(case_id,kind,at) VALUES(?,?,?)",
            (case_id, kind, int(time.time())),
        )

    @staticmethod
    def get(db, workspace, case_id):
        row = db.execute(
            "SELECT * FROM cases WHERE workspace=? AND id=?", (workspace, case_id)
        ).fetchone()
        if row is None:
            raise Missing("Case not found")
        return row

    def request(self, workspace, order_id, reason, source, amount=None):
        status, amount = assess(order_id, amount)
        if status != "pending_human_approval":
            return status, None
        order = lookup(order_id)
        with self.connection(True) as db:
            existing = db.execute(
                "SELECT id FROM cases WHERE workspace=? AND order_id=?",
                (workspace, order_id),
            ).fetchone()
            if existing:
                return "existing_case", existing["id"]
            case_id = uuid.uuid4().hex
            db.execute(
                """INSERT INTO cases
                       (id,workspace,order_id,amount,reason,source,status,created,item,days,paid,previous)
                       VALUES(?,?,?,?,?,?,'pending',?,?,?,?,?)""",
                (
                    case_id,
                    workspace,
                    order_id,
                    amount,
                    reason,
                    source,
                    int(time.time()),
                    order["item"],
                    order["days_since_delivery"],
                    order["paid_cents"],
                    order["refunded_cents"],
                ),
            )
            if order["outcome"] == "stripe":
                db.execute(
                    "INSERT INTO stripe_attempts(case_id,mode) VALUES(?,?)",
                    (case_id, self.provider.mode),
                )
            self.event(db, case_id, "requested")
            return status, case_id

    def review(self, workspace, case_id, decision, reviewer):
        with self.connection(True) as db:
            row = self.get(db, workspace, case_id)
            if row["status"] != "pending":
                raise Conflict("This case was already reviewed")
            reviews = {}
            key = row["order_id"]
            record_review(key, decision, reviewer, [key], reviews)
            status = {"approve": "approved", "reject": "rejected"}[decision]
            db.execute(
                "UPDATE cases SET status=?,reviewer=? WHERE id=?",
                (status, reviews[key]["reviewer"], case_id),
            )
            self.event(db, case_id, status)
        return status

    @staticmethod
    def checked_order(row):
        original = lookup(row["order_id"])
        if (
            not original
            or original["paid_cents"] != row["paid"]
            or original["refunded_cents"] != row["previous"]
        ):
            raise Conflict("The order changed. Check the payment before retrying.")
        status, _ = assess(row["order_id"], row["amount"])
        if status != "pending_human_approval":
            raise Conflict("Order no longer eligible")
        return original

    def _sandbox(self, workspace, case_id):
        # Commit the provider receipt independently: a lost reply must not pay twice.
        with self.connection(True) as db:
            row = self.get(db, workspace, case_id)
            if row["status"] == "refunded":
                return "refunded"
            if row["status"] != "approved":
                raise Conflict("Only approved cases can be processed")
            if db.execute(
                "SELECT 1 FROM receipts WHERE case_id=?", (case_id,)
            ).fetchone():
                return "reconcile"
            key = row["order_id"]
            original = self.checked_order(row)
            charge = {**original, "paid_cents": row["amount"]}
            review = {"decision": "approve", "reviewer": row["reviewer"]}
            result = {}
            if (
                simulate_refund(key, {key: charge}, {key: review}, result)
                != "refund_simulated"
            ):
                raise Conflict("Simulation refused")
            self.event(db, case_id, "submitted")
            if original["outcome"] == "decline":
                db.execute("UPDATE cases SET status='declined' WHERE id=?", (case_id,))
                self.event(db, case_id, "declined")
                return "declined"
            db.execute(
                "INSERT INTO receipts VALUES(?,?,?)",
                (case_id, "sim_" + uuid.uuid4().hex[:16], result[key]),
            )
            if original["outcome"] == "timeout":
                self.event(db, case_id, "timeout")
                return "timeout"
            return "ok"

    def attempt(self, db, case_id):
        attempt = db.execute(
            "SELECT * FROM stripe_attempts WHERE case_id=?", (case_id,)
        ).fetchone()
        if attempt and attempt["mode"] != self.provider.mode:
            raise Conflict("Reopen this case with its original payment provider.")
        return attempt

    def process(self, workspace, case_id):
        with self.connection(True) as db:
            row = self.get(db, workspace, case_id)
            if row["status"] == "refunded":
                return "refunded"
            if row["status"] != "approved":
                raise Conflict("Only approved cases can be processed")
            attempt = self.attempt(db, case_id)
            if attempt:
                if attempt["refund_id"]:
                    return "awaiting_confirmation"
                self.checked_order(row)
                if attempt["started"] is None:
                    db.execute(
                        "UPDATE stripe_attempts SET started=? WHERE case_id=?",
                        (int(time.time()), case_id),
                    )
                    self.event(db, case_id, "stripe_started")
                    attempt = self.attempt(db, case_id)
        if attempt:
            return self.submit_stripe(row, attempt)
        result = self._sandbox(workspace, case_id)
        if result not in ("ok", "reconcile"):
            return result
        with self.connection(True) as db:
            row = self.get(db, workspace, case_id)
            if row["status"] == "approved":
                db.execute("UPDATE cases SET status='refunded' WHERE id=?", (case_id,))
                self.event(
                    db, case_id, "reconciled" if result == "reconcile" else "refunded"
                )
        return "refunded"

    def submit_stripe(self, row, attempt):
        # No database lock across I/O. Concurrent starts use identical provider keys.
        case_id = row["id"]
        if attempt["payment_id"]:
            existing = self.provider.find_refund(row, attempt["payment_id"])
            if existing:
                return self.save_refund_id(row, existing)
        if time.time() - attempt["started"] >= 23 * 3600:
            raise Conflict("Retry window expired. Check Stripe manually.")
        payment = attempt["payment_id"] or self.provider.payment(row)
        with self.connection(True) as db:
            current = self.attempt(db, case_id)
            require(current["payment_id"] in (None, payment))
            if current["refund_id"]:
                return (
                    self.get(db, row["workspace"], case_id)["status"]
                    if current["event_id"]
                    else "awaiting_confirmation"
                )
            db.execute(
                "UPDATE stripe_attempts SET payment_id=? WHERE case_id=?",
                (payment, case_id),
            )
        refund = self.provider.refund(row, payment)
        return self.save_refund_id(row, refund)

    def save_refund_id(self, row, refund):
        case_id = row["id"]
        with self.connection(True) as db:
            current = self.attempt(db, case_id)
            require(current["refund_id"] in (None, refund))
            if not current["refund_id"]:
                db.execute(
                    "UPDATE stripe_attempts SET refund_id=? WHERE case_id=?",
                    (refund, case_id),
                )
                self.event(db, case_id, "stripe_pending")
            if current["event_id"]:
                return self.get(db, row["workspace"], case_id)["status"]
        return "awaiting_confirmation"

    def notification(self, workspace, case_id):
        with self.connection() as db:
            row = self.get(db, workspace, case_id)
            attempt = self.attempt(db, case_id)
            if not attempt or not attempt["payment_id"]:
                raise Conflict("Submit the approved test refund first.")
        if not attempt["refund_id"]:
            existing = self.provider.find_refund(row, attempt["payment_id"])
            if not existing:
                raise Conflict("No matching refund found. Retry the original case.")
            self.save_refund_id(row, existing)
            with self.connection() as db:
                attempt = self.attempt(db, case_id)
        event = self.provider.notification(attempt, row["amount"])
        if event is None:
            return "awaiting_confirmation"
        refund = event_refund(event)
        validate_refund(refund, row, attempt["payment_id"])
        require(
            event.get("livemode") is False
            and event.get("type") in REFUND_EVENTS
            and str(event.get("id")).startswith("evt_")
            and attempt["event_id"] in (None, event["id"])
            and refund.get("id") == attempt["refund_id"]
            and refund.get("status") in TERMINAL
        )
        with self.connection(True) as db:
            current = self.attempt(db, case_id)
            if current["event_id"]:
                db.execute(
                    "UPDATE stripe_attempts SET duplicates=duplicates+1 WHERE case_id=?",
                    (case_id,),
                )
                if not current["duplicates"]:
                    self.event(db, case_id, "stripe_duplicate")
                return "duplicate_ignored"
            require(self.get(db, workspace, case_id)["status"] == "approved")
            status = "refunded" if refund["status"] == "succeeded" else "declined"
            db.execute(
                "UPDATE stripe_attempts SET event_id=? WHERE case_id=?",
                (event["id"], case_id),
            )
            if status == "refunded":
                db.execute(
                    "INSERT INTO receipts VALUES(?,?,?)",
                    (case_id, refund["id"], row["amount"]),
                )
            db.execute("UPDATE cases SET status=? WHERE id=?", (status, case_id))
            self.event(db, case_id, "stripe_" + status)
            return status

    def cases(self, workspace):
        with self.connection() as db:
            rows = db.execute(
                """SELECT c.*, r.ref, s.mode, s.started, s.refund_id, s.event_id,
                       s.payment_id IS NOT NULL AS payment_created,
                       s.duplicates FROM cases c LEFT JOIN stripe_attempts s
                              ON c.id=s.case_id LEFT JOIN receipts r
                              ON c.id=r.case_id AND c.status='refunded'
                              WHERE workspace=? ORDER BY c.rowid DESC""",
                (workspace,),
            ).fetchall()
            data = []
            for row in rows:
                item = dict(row)
                del item["workspace"]
                if item["refund_id"] and item["status"] == "approved":
                    item["status"] = "awaiting_confirmation"
                item["events"] = [
                    dict(e)
                    for e in db.execute(
                        "SELECT kind,at FROM events WHERE case_id=? ORDER BY id",
                        (row["id"],),
                    )
                ]
                data.append(item)
            return data
