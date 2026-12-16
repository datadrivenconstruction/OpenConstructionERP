# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One error type for the requirement specification service, mapped to HTTP by the router.

``code`` is stable and is also the message key ``requirement_spec.errors.<code>``.
"""

from __future__ import annotations

from typing import Any


class RequirementSpecError(Exception):
    """A refused requirement specification operation."""

    def __init__(self, code: str, status_code: int = 422, *, violations: list[dict[str, Any]] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.violations = violations or []

    def as_detail(self, message: str) -> dict[str, Any]:
        """The ``detail`` body of the HTTP error."""
        body: dict[str, Any] = {
            "code": self.code,
            "message_key": f"requirement_spec.errors.{self.code}",
            "message": message,
        }
        if self.violations:
            body["violations"] = self.violations
        return body


def not_found(code: str) -> RequirementSpecError:
    """A 404 that does not say whether the row exists in another project."""
    return RequirementSpecError(code, 404)


def conflict(code: str, **kw: Any) -> RequirementSpecError:
    """A 409: the state of the record does not allow this now."""
    return RequirementSpecError(code, 409, **kw)
