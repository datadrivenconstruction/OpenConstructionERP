"""Activity task types for 4D: how the work changes an element's appearance."""

from __future__ import annotations

from typing import Any

TASK_TYPES: tuple[str, ...] = ("construct", "demolish", "temporary", "install", "maintain")
DEFAULT_TASK_TYPE = "construct"
TASK_TYPE_PATTERN = "^(" + "|".join(TASK_TYPES) + ")$"


def normalize_task_type(value: Any) -> str:
    """A known task type, lower-cased; anything else is the default (imports are lenient)."""
    text = str(value or "").strip().lower()
    return text if text in TASK_TYPES else DEFAULT_TASK_TYPE
