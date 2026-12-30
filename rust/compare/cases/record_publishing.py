"""Record publishing: the kinds of records."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases("/api/v1/record-publishing/kinds/")
EMPTY = CASES[:1]
