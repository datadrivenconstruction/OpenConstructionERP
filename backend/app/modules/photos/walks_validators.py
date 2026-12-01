# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site walk validation rules (rule set ``site_walks``).

The rules read one snapshot of a walk that :class:`WalksService` assembles::

    {"walk": {"id", "status", "document_id", "plan_level"},
     "points": [{"id", "station", "x", "y", "heading_deg",
                 "photo": {"id", "is_panorama", "width", "height"} | None}]}

* ``site_walks.point_on_sheet`` (ERROR): the point lies inside the sheet (0..1 both ways).
* ``site_walks.heading_present`` (WARNING): the point records which way the panorama faces,
  without which neighbour hotspots and issue directions cannot be placed.
* ``site_walks.point_captured`` (WARNING on a completed walk, INFO before): every point has a photo.
* ``site_walks.photo_is_panorama`` (INFO): the attached photo is a 360 capture.
* ``site_walks.panorama_resolution`` (WARNING): the panorama is at least 4096 px wide.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.i18n import t
from app.core.panorama import MIN_PANORAMA_WIDTH
from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
    validation_engine,
)
from app.modules.photos.walk_logic import on_sheet

logger = logging.getLogger(__name__)

RULE_SET = "site_walks"


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _points(context: ValidationContext) -> list[dict[str, Any]]:
    return [p for p in _data(context).get("points") or [] if isinstance(p, dict)]


def _locale(context: ValidationContext) -> str | None:
    value = (context.metadata or {}).get("locale")
    return str(value) if value else None


def _result(
    rule: ValidationRule,
    passed: bool,
    ref: str,
    message: str,
    *,
    severity: Severity | None = None,
    suggestion: str | None = None,
) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=severity or rule.severity,
        category=rule.category,
        passed=passed,
        message="OK" if passed else message,
        element_ref=ref,
        details={},
        suggestion=None if passed else suggestion,
    )


class PointOnSheet(ValidationRule):
    rule_id = "site_walks.point_on_sheet"
    name = "Capture point lies on the sheet"
    standard = RULE_SET
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Every capture point is inside the drawing sheet or plan level it was placed on"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = _locale(context)
        return [
            _result(
                self,
                on_sheet(p.get("x"), p.get("y")),
                str(p.get("id")),
                t("photos.walk_validation.point_off_sheet", loc, station=p.get("station") or ""),
                suggestion=t("photos.walk_validation.point_off_sheet_fix", loc),
            )
            for p in _points(context)
        ]


class HeadingPresent(ValidationRule):
    rule_id = "site_walks.heading_present"
    name = "Capture heading is known"
    standard = RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "Every capture point records the direction the panorama centre faces on the sheet"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = _locale(context)
        return [
            _result(
                self,
                p.get("heading_deg") is not None,
                str(p.get("id")),
                t("photos.walk_validation.heading_missing", loc, station=p.get("station") or ""),
                suggestion=t("photos.walk_validation.heading_missing_fix", loc),
            )
            for p in _points(context)
        ]


class PointCaptured(ValidationRule):
    rule_id = "site_walks.point_captured"
    name = "Every point has a photo"
    standard = RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "A completed walk has a photo at every planned point"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = _locale(context)
        completed = (_data(context).get("walk") or {}).get("status") == "completed"
        return [
            _result(
                self,
                p.get("photo") is not None,
                str(p.get("id")),
                t("photos.walk_validation.point_not_captured", loc, station=p.get("station") or ""),
                severity=Severity.WARNING if completed else Severity.INFO,
                suggestion=t("photos.walk_validation.point_not_captured_fix", loc),
            )
            for p in _points(context)
        ]


class PhotoIsPanorama(ValidationRule):
    rule_id = "site_walks.photo_is_panorama"
    name = "Point photo is a 360 panorama"
    standard = RULE_SET
    severity = Severity.INFO
    category = RuleCategory.CONSISTENCY
    description = "Photos attached to walk points are 360 captures, so the whole room can be reviewed"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = _locale(context)
        return [
            _result(
                self,
                bool(p["photo"].get("is_panorama")),
                str(p.get("id")),
                t("photos.walk_validation.not_panorama", loc, station=p.get("station") or ""),
                suggestion=t("photos.walk_validation.not_panorama_fix", loc),
            )
            for p in _points(context)
            if isinstance(p.get("photo"), dict)
        ]


class PanoramaResolution(ValidationRule):
    rule_id = "site_walks.panorama_resolution"
    name = "Panorama is sharp enough"
    standard = RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = f"A panorama is at least {MIN_PANORAMA_WIDTH} px wide, so details stay readable"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = _locale(context)
        out: list[RuleResult] = []
        for p in _points(context):
            photo = p.get("photo")
            if not isinstance(photo, dict) or not photo.get("is_panorama") or not photo.get("width"):
                continue
            width = int(photo["width"])
            out.append(
                _result(
                    self,
                    width >= MIN_PANORAMA_WIDTH,
                    str(p.get("id")),
                    t(
                        "photos.walk_validation.panorama_small",
                        loc,
                        station=p.get("station") or "",
                        width=width,
                        min=MIN_PANORAMA_WIDTH,
                    ),
                    suggestion=t("photos.walk_validation.panorama_small_fix", loc),
                )
            )
        return out


RULES: tuple[ValidationRule, ...] = (
    PointOnSheet(),
    HeadingPresent(),
    PointCaptured(),
    PhotoIsPanorama(),
    PanoramaResolution(),
)
RULE_IDS: tuple[str, ...] = tuple(r.rule_id for r in RULES)


def register_walk_rules() -> None:
    """Register the walk rules under the ``site_walks`` rule set."""
    for rule in RULES:
        rule_registry.register(rule, [RULE_SET])
    logger.debug("photos: registered %d site walk rules", len(RULES))


async def evaluate_walk(snapshot: dict[str, Any], *, target_id: str = "", locale: str | None = None) -> dict[str, Any]:
    """Run the ``site_walks`` rule set and return a traffic light plus the failed findings."""
    try:
        report = await validation_engine.validate(
            data=snapshot,
            rule_sets=[RULE_SET],
            target_type="site_walk",
            target_id=target_id,
            metadata={"locale": locale} if locale else None,
        )
    except Exception:  # noqa: BLE001 - findings augment a read, never break it
        logger.warning("site walk validation failed for %s", target_id, exc_info=True)
        return {"status": "unknown", "score": None, "findings": []}
    findings = [
        {
            "rule_id": r.rule_id,
            "severity": str(r.severity.value if hasattr(r.severity, "value") else r.severity),
            "message": r.message,
            "element_ref": r.element_ref,
            "suggestion": r.suggestion,
        }
        for r in report.results
        if not r.passed and not r.is_engine_error
    ]
    status = report.status
    return {
        "status": str(status.value if hasattr(status, "value") else status),
        "score": report.score,
        "findings": findings,
    }
