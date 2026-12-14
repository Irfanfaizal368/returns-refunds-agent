"""Frozen order snapshots for a fictional USD store. No customer records."""

from return_decision import assess_return

ORDERS = {
    "A101": ("Studio headphones", 10, 12900, 0, "ok"),
    "A102": ("Canvas tote", 31, 4800, 0, "ok"),
    "A103": ("Travel mug", 30, 3500, 0, "ok"),
    "A104": ("Desk lamp", None, 8900, 0, "ok"),
    "A105": ("Field notebook", 7, 1900, 1900, "ok"),
    "A106": ("Running cap", -1, 2900, 0, "ok"),
    "A107": ("Bluetooth speaker", 5, 7500, 0, "decline"),
    "A108": ("Weekender bag", 8, 15900, 0, "timeout"),
    "A109": ("Linen shirt", 14, 6500, 1500, "ok"),
    "A110": ("Travel adapter", 6, 2400, 0, "stripe"),
}


def lookup(order_id):
    if order_id not in ORDERS:
        return None
    item, days, paid, refunded, outcome = ORDERS[order_id]
    return dict(
        item=item,
        days_since_delivery=days,
        paid_cents=paid,
        refunded_cents=refunded,
        outcome=outcome,
    )


def assess(order_id, amount=None):
    order = lookup(order_id)
    status = assess_return(order_id, {order_id: order})
    if status != "pending_human_approval":
        return status, None
    remaining = order["paid_cents"] - order["refunded_cents"]
    if remaining <= 0:
        return "already_refunded", None
    if amount is None:
        amount = remaining
    if type(amount) is not int or not 0 < amount <= remaining:
        return "invalid_amount", None
    return status, amount
