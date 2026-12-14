def record_review(order_id, decision, reviewer, queue, reviews):
    if order_id in reviews:
        raise ValueError("Order already reviewed")
    if order_id not in queue:
        raise ValueError("Order not in review queue")
    if decision not in ("approve", "reject"):
        raise ValueError("Choose approve or reject")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Reviewer name required")

    reviews[order_id] = {"decision": decision, "reviewer": reviewer.strip()}
    queue.remove(order_id)
