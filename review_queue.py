from return_decision import assess_return


def build_review_queue(requested_ids, orders):
    queue = []
    for order_id in dict.fromkeys(requested_ids):
        if assess_return(order_id, orders) == "pending_human_approval":
            queue.append(order_id)
    return queue
