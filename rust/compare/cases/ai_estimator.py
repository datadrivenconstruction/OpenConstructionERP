"""AI estimator: what its wizard offers."""

import shipped
from shipped import TABLES, seed

__all__ = ["CASES", "EMPTY", "TABLES", "seed"]

CASES = shipped.cases(
    "/api/v1/ai-estimator/meta",
    "/api/v1/ai-estimator/catalogues",
    "/api/v1/ai-estimator/project-types",
)
EMPTY = CASES[:1]
