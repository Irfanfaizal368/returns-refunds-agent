from return_decision import assess_return


def simulate_refund(order_id, orders, reviews, refunds):
    if order_id in refunds:
        return "already_refunded"

    status = assess_return(order_id, orders)
    if status != "pending_human_approval":
        return status

    review = reviews.get(order_id, {})
    reviewer = review.get("reviewer")
    if review.get("decision") != "approve":
        return "not_approved"
    if not isinstance(reviewer, str) or not reviewer.strip():
        return "not_approved"

    amount = orders[order_id].get("paid_cents")
    if type(amount) is not int or amount <= 0:
        return "invalid_amount"

    refunds[order_id] = amount
    return "refund_simulated"
