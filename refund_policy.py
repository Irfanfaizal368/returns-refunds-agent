def within_return_window(days_since_delivery: int) -> bool:
    return 0 <= days_since_delivery <= 30
