"""One return per sample order per workspace. SQLite transactions serialize writers."""

import sqlite3
import time
import uuid
from contextlib import closing, contextmanager

from catalog import assess, lookup
from human_review import record_review
from refund_simulator import simulate_refund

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
"""


class Conflict(Exception):
    pass


class Missing(Exception):
    pass


class Ledger:
    def __init__(self, path):
        self.path = path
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
            original = lookup(key)
            if (
                not original
                or original["paid_cents"] != row["paid"]
                or original["refunded_cents"] != row["previous"]
            ):
                raise Conflict("The order changed. Check the payment before retrying.")
            status, amount = assess(key, row["amount"])
            if status != "pending_human_approval":
                raise Conflict("Order no longer eligible")
            charge = {**original, "paid_cents": amount}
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

    def process(self, workspace, case_id):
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

    def cases(self, workspace):
        with self.connection() as db:
            rows = db.execute(
                """SELECT c.*, r.ref FROM cases c LEFT JOIN receipts r
                              ON c.id=r.case_id AND c.status='refunded'
                              WHERE workspace=? ORDER BY c.rowid DESC""",
                (workspace,),
            ).fetchall()
            data = []
            for row in rows:
                item = dict(row)
                del item["workspace"]
                item["events"] = [
                    dict(e)
                    for e in db.execute(
                        "SELECT kind,at FROM events WHERE case_id=? ORDER BY id",
                        (row["id"],),
                    )
                ]
                data.append(item)
            return data
