import re
from decimal import Decimal


def parse_limit(value: str) -> Decimal:
    """Parse a positive USD limit matching the database's numeric precision."""
    if re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value) is None:
        raise ValueError("Enter a USD limit up to 9999999999.99 with at most two decimal places.")

    limit = Decimal(value)
    if limit <= 0:
        raise ValueError("The USD limit must be greater than zero.")
    return limit
