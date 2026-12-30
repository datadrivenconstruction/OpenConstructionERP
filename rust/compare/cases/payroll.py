"""Payroll: the rule profiles the code brings."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases("/api/v1/payroll/rule-profiles/", who="manager")
EMPTY = CASES[:1]
