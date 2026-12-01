"""Conversion pricing and persistent import operations.

Credit amounts are represented in quarter-credit units in SQLite.
"""
from .filters import integer


EMAIL_ESTIMATE = 6
EMAIL_MAX = 8
PROFILE_PRICE = 2


def pricing(count, email, profile, extra=0):
    count = integer(count, 1, 1_000_000)
    if type(email) is not bool or type(profile) is not bool:
        raise ValueError("Choose whether to include email and profile details.")
    estimate_rate = email * EMAIL_ESTIMATE + profile * PROFILE_PRICE + extra
    maximum_rate = email * EMAIL_MAX + profile * PROFILE_PRICE + extra
    return {"count": count, "estimate": count * estimate_rate / 4, "maximum": count * maximum_rate / 4,
            "rates": {"email": EMAIL_ESTIMATE / 4 if email else 0, "profile": PROFILE_PRICE / 4 if profile else 0,
                      "extras": extra / 4}, "reserve_units": count * maximum_rate}
