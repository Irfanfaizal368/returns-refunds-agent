from order_lookup import find_order
from refund_policy import within_return_window


def assess_return(order_id, orders):
    order = find_order(order_id, orders)
    if order is None:
        return "order_not_found"

    days = order.get("days_since_delivery")
    if type(days) is not int or days < 0:
        return "check_delivery_date"

    if within_return_window(days):
        return "pending_human_approval"
    return "outside_return_window"
