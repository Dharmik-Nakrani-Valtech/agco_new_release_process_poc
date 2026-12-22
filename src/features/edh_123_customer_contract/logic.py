"""EDH-123 business logic, kept free of Spark so it can be unit-tested."""
from __future__ import annotations

import datetime as dt


def is_active(contract_start: dt.date, contract_end: dt.date | None, on: dt.date) -> bool:
    """A contract is active from its start date until (and including) its end date."""
    return contract_start <= on and (contract_end is None or on <= contract_end)
