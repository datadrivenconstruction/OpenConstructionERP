"""Owner schedule: the form of a profile."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases("/api/v1/owner-schedule/profiles/schema")
EMPTY = CASES[:1]
