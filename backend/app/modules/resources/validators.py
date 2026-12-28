# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Resource-assignment validation rules.

An assignment can now name the schedule activity it staffs. That link is only
worth having if something reads it and objects, so these rules are that reader:

* ``resources.assignment_outside_activity_window`` - WARNING. The assignment
  names an activity but is booked partly or wholly outside that activity's own
  dates, so the histogram loads a bar the work does not sit on.
* ``resources.assignment_target_ambiguous`` - WARNING. The assignment names
  both a schedule activity and a to-do task. Those are two different objects
  in two different registers; an assignment that means both means neither.
* ``resources.assignment_activity_missing`` - WARNING. The assignment names an
  activity the caller looked for and did not find, which is what a deleted
  activity id looks like from here. Not a cross-project one: the lookup is not
  project-scoped, so an activity in another project resolves and this rule
  stays quiet about it.
* ``resources.levelling_negative_capacity`` - ERROR. A resource in a levelling
  run declares a capacity below zero; the scheduler uses zero.
* ``resources.levelling_dependency_cycle`` - ERROR. Schedule links form a loop;
  the scheduler leaves those activities where they are.
* ``resources.levelling_booking_exceeds_capacity`` - WARNING. A booking asks for
  more than the resource's daily capacity, so no date can fit it.

* ``resources.effort_remaining_missing`` - WARNING. Work is in progress against
  planned hours, but nobody estimated the hours left, so there is no forecast.
* ``resources.effort_over_plan`` - WARNING. Actual plus remaining hours, or the
  actual hours alone, exceed the planned hours.
* ``resources.effort_left_on_completed`` - WARNING. A completed assignment still
  states hours left.

The rules take a plain dict rather than ORM instances so they stay unit
testable without a session. The caller assembles it, because a rule has no
database of its own:

    {
        "assignment": Assignment,
        "activity": Activity | None,
        "activity_lookup_available": bool,
        "actual_h": Decimal | None,
    }

``activity`` is None both when the assignment names no activity and when it
names one that could not be loaded. Those two cases are not the same and the
rules tell them apart by reading ``assignment.activity_id``, never by the
absence of the activity alone.

``activity_lookup_available`` separates a third case that otherwise hides
inside the second: on an install without the schedule module there is nothing
to look the activity up in, so every assignment carrying an ``activity_id``
would be accused of staffing a deleted bar. False means the caller could not
ask the question, and a rule that needs the answer stays quiet. It defaults to
True when absent, so a payload written before this key existed keeps its
meaning.

Registration follows the module convention: :func:`register_resources_rules`
is idempotent, is called from the module's ``on_startup`` hook, and is called
again by the tests because no test process runs application startup.
"""

from __future__ import annotations

import logging
from datetime import date as _date
from datetime import datetime
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.resources.effort import LEFT_ON_COMPLETED, OVER_PLAN, REMAINING_MISSING, effort_summary

logger = logging.getLogger(__name__)

# The rule set every resources rule registers under.
RESOURCES_RULE_SET = "resources"


def _payload(context: ValidationContext) -> dict[str, Any]:
    """Read the rule payload out of the context, tolerating an empty run."""
    data = context.data
    return data if isinstance(data, dict) else {}


def _ok(rule: ValidationRule, message: str) -> RuleResult:
    """A single passing result, so a clean run still counts as checked."""
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=True,
        message=message,
    )


def _as_date(value: Any) -> _date | None:
    """Coerce a schedule date to a ``date``, or None when it is unreadable.

    Schedule activities store their dates as ISO strings rather than as date
    columns, and the strings in the wild carry a time part about as often as
    not. Anything that does not parse is treated as absent: a rule must not
    invent a window out of a value it could not read.
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return _date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _activity_label(activity: Any) -> str:
    """Best-effort human name for an activity, for the finding message."""
    for attr in ("activity_code", "wbs_code", "name"):
        value = getattr(activity, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return str(getattr(activity, "id", "?"))


class AssignmentOutsideActivityWindow(ValidationRule):
    """A booking sits outside the dates of the activity it claims to staff."""

    rule_id = "resources.assignment_outside_activity_window"
    name = "Assignment outside its activity window"
    standard = "resources"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "An assignment that names a schedule activity is booked outside that activity's own dates."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        payload = _payload(context)
        assignment = payload.get("assignment")
        activity = payload.get("activity")
        if assignment is None:
            return [_ok(self, "No assignment supplied; nothing to check.")]
        if assignment.activity_id is None or activity is None:
            return [_ok(self, "The assignment names no resolvable schedule activity.")]

        window_start = _as_date(getattr(activity, "start_date", None))
        window_end = _as_date(getattr(activity, "end_date", None))
        if window_start is None or window_end is None:
            # An activity without readable dates bounds nothing. Saying so is
            # honest; flagging the assignment would blame the wrong record.
            return [_ok(self, "The activity carries no readable date window.")]

        booked_start = assignment.start_at.date()
        booked_end = assignment.end_at.date()
        before = (window_start - booked_start).days
        after = (booked_end - window_end).days
        if before <= 0 and after <= 0:
            return [_ok(self, "The assignment sits inside its activity's window.")]

        label = _activity_label(activity)
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=False,
                message=(
                    f"The assignment runs {booked_start.isoformat()} to {booked_end.isoformat()}, "
                    f"outside activity {label} ({window_start.isoformat()} to {window_end.isoformat()})."
                ),
                element_ref=str(assignment.id) if assignment.id else None,
                suggestion=(
                    "Move the assignment inside the activity's dates, or reschedule the activity to cover the work."
                ),
                details={
                    "activity_id": str(assignment.activity_id),
                    "activity_label": label,
                    "activity_start": window_start.isoformat(),
                    "activity_end": window_end.isoformat(),
                    "assignment_start": booked_start.isoformat(),
                    "assignment_end": booked_end.isoformat(),
                    "days_early": max(before, 0),
                    "days_late": max(after, 0),
                },
            )
        ]


class AssignmentTargetAmbiguous(ValidationRule):
    """A booking names both a schedule activity and a to-do task."""

    rule_id = "resources.assignment_target_ambiguous"
    name = "Assignment names two different targets"
    standard = "resources"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "An assignment names both a schedule activity and a to-do task, which are two different objects."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        payload = _payload(context)
        assignment = payload.get("assignment")
        if assignment is None:
            return [_ok(self, "No assignment supplied; nothing to check.")]
        if assignment.activity_id is None or assignment.task_id is None:
            return [_ok(self, "The assignment names at most one target.")]

        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=False,
                message=(
                    "The assignment names a schedule activity and a to-do task at once, "
                    "so neither register can be trusted to hold the whole booking."
                ),
                element_ref=str(assignment.id) if assignment.id else None,
                suggestion="Clear whichever of the activity or the task the booking does not actually staff.",
                details={
                    "activity_id": str(assignment.activity_id),
                    "task_id": str(assignment.task_id),
                },
            )
        ]


class AssignmentActivityMissing(ValidationRule):
    """A booking names an activity nobody can resolve."""

    rule_id = "resources.assignment_activity_missing"
    name = "Assignment names an unresolvable activity"
    standard = "resources"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "An assignment carries an activity id that resolves to no schedule activity."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        payload = _payload(context)
        assignment = payload.get("assignment")
        if assignment is None:
            return [_ok(self, "No assignment supplied; nothing to check.")]
        if assignment.activity_id is None:
            return [_ok(self, "The assignment names no schedule activity.")]
        if not payload.get("activity_lookup_available", True):
            # No schedule module to look in. An activity that cannot be sought
            # is not an activity that is gone, and only one of those is a fault
            # of the assignment.
            return [_ok(self, "The schedule register is not installed, so the link cannot be checked.")]
        if payload.get("activity") is not None:
            return [_ok(self, "The assignment's activity resolves.")]

        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=False,
                message=f"Activity {assignment.activity_id} does not exist, so this booking staffs nothing.",
                element_ref=str(assignment.id) if assignment.id else None,
                suggestion="Point the assignment at a live activity, or clear the link.",
                details={"activity_id": str(assignment.activity_id)},
            )
        ]


def _levelling(context: ValidationContext) -> dict[str, Any] | None:
    """The levelling input (``tasks``, ``links``, ``calendars``) when the caller is the scheduler."""
    data = _payload(context).get("levelling")
    return data if isinstance(data, dict) else None


def _fail(rule: ValidationRule, message: str, ref: str | None, suggestion: str, details: dict[str, Any]) -> RuleResult:
    return RuleResult(
        rule_id=rule.rule_id,
        rule_name=rule.name,
        severity=rule.severity,
        category=rule.category,
        passed=False,
        message=message,
        element_ref=ref,
        suggestion=suggestion,
        details=details,
    )


class LevellingNegativeCapacity(ValidationRule):
    """A resource declares a capacity below zero; the scheduler treats it as zero."""

    rule_id = "resources.levelling_negative_capacity"
    name = "Resource capacity below zero"
    standard = "resources"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A resource taking part in levelling declares a negative capacity."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _levelling(context)
        if data is None:
            return [_ok(self, "No levelling input supplied; nothing to check.")]
        out = [
            _fail(
                self,
                f"Resource {rid} declares {cal.capacity_percent}% capacity; levelling uses 0%.",
                str(rid),
                "Set the resource capacity to zero or more.",
                {"capacity_percent": cal.capacity_percent},
            )
            for rid, cal in sorted(data.get("calendars", {}).items())
            if cal.capacity_percent is not None and cal.capacity_percent < 0
        ]
        return out or [_ok(self, "Every resource capacity is zero or more.")]


class LevellingDependencyCycle(ValidationRule):
    """Activities depend on each other in a loop, so no order satisfies the links."""

    rule_id = "resources.levelling_dependency_cycle"
    name = "Cyclic activity dependencies"
    standard = "resources"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Schedule links form a loop; the activities in it are left where they are."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        from app.modules.resources.levelling import find_cycles

        data = _levelling(context)
        if data is None:
            return [_ok(self, "No levelling input supplied; nothing to check.")]
        cycles = find_cycles([t.id for t in data.get("tasks", ())], list(data.get("links", ())))
        out = [
            _fail(
                self,
                f"{len(comp)} activities depend on each other in a loop.",
                comp[0],
                "Remove one of the links in the loop in the schedule.",
                {"task_ids": comp},
            )
            for comp in cycles
        ]
        return out or [_ok(self, "The dependencies contain no loop.")]


class LevellingBookingExceedsCapacity(ValidationRule):
    """A booking asks for more than the resource can ever give on one day."""

    rule_id = "resources.levelling_booking_exceeds_capacity"
    name = "Booking above resource capacity"
    standard = "resources"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "A booking's allocation is above the resource's daily capacity, so no date can fit it."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _levelling(context)
        if data is None:
            return [_ok(self, "No levelling input supplied; nothing to check.")]
        cals = data.get("calendars", {})
        out = []
        for t in data.get("tasks", ()):
            for bk in t.bookings:
                cal = cals.get(bk.resource_id)
                if cal is None or cal.capacity_percent is None or bk.percent <= max(0, cal.capacity_percent):
                    continue
                out.append(
                    _fail(
                        self,
                        f"Booking of {bk.percent:g}% exceeds the {cal.capacity_percent:g}% the resource has.",
                        bk.assignment_id,
                        "Lower the allocation or split the work across more resources.",
                        {"task_id": t.id, "resource_id": bk.resource_id, "percent": bk.percent},
                    )
                )
        return out or [_ok(self, "Every booking fits the daily capacity of its resource.")]


class _EffortRule(ValidationRule):
    """Shared shape of the effort rules: one code of ``effort_summary``, one message."""

    code = ""
    standard = "resources"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    suggestion = ""

    def _message(self, planned: Any, summary: dict[str, Any]) -> str:
        raise NotImplementedError

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _payload(context)
        assignment = data.get("assignment")
        actual = data.get("actual_h")
        if assignment is None or actual is None:
            return [_ok(self, "No assignment hours supplied; nothing to check.")]
        planned = getattr(assignment, "planned_effort_h", None)
        summary = effort_summary(
            status=getattr(assignment, "status", "") or "",
            planned_h=planned,
            actual_h=actual,
            remaining_h=getattr(assignment, "remaining_effort_h", None),
        )
        if self.code not in summary["warnings"]:
            return [_ok(self, "The hours of this assignment are consistent.")]
        return [
            _fail(
                self,
                self._message(planned, summary),
                str(getattr(assignment, "id", "") or "") or None,
                self.suggestion,
                {
                    "planned_h": None if planned is None else str(planned),
                    **{k: None if v is None else str(v) for k, v in summary.items() if k != "warnings"},
                },
            )
        ]


class EffortRemainingMissing(_EffortRule):
    """Work is under way against a plan and nobody said how much is left."""

    code = REMAINING_MISSING
    rule_id = f"resources.{REMAINING_MISSING}"
    name = "Remaining hours not estimated"
    category = RuleCategory.COMPLETENESS
    description = "An assignment in progress has planned hours but no estimate of the hours left."
    suggestion = "Enter the hours still needed; 0 when the work is done."

    def _message(self, planned: Any, summary: dict[str, Any]) -> str:
        return f"{summary['actual_h']} of {planned} planned hours are used and the hours left are not estimated."


class EffortOverPlan(_EffortRule):
    """The forecast, or the hours already booked, exceed the plan."""

    code = OVER_PLAN
    rule_id = f"resources.{OVER_PLAN}"
    name = "Effort above plan"
    description = "Actual plus remaining hours of an assignment exceed its planned hours."
    suggestion = "Check the hours left, or agree a new plan."

    def _message(self, planned: Any, summary: dict[str, Any]) -> str:
        if summary["forecast_h"] is None:
            return f"{summary['actual_h']} hours are booked against a plan of {planned}."
        return f"The forecast is {summary['forecast_h']} hours, {summary['difference_h']} above the plan of {planned}."


class EffortLeftOnCompleted(_EffortRule):
    """A completed assignment that still says work is left."""

    code = LEFT_ON_COMPLETED
    rule_id = f"resources.{LEFT_ON_COMPLETED}"
    name = "Hours left on completed work"
    description = "A completed assignment still has remaining hours."
    suggestion = "Set the hours left to 0, or reopen the work."

    def _message(self, planned: Any, summary: dict[str, Any]) -> str:
        return f"The assignment is completed but {summary['remaining_h']} hours are still marked as left."


RESOURCES_RULES: tuple[type[ValidationRule], ...] = (
    AssignmentOutsideActivityWindow,
    AssignmentTargetAmbiguous,
    AssignmentActivityMissing,
    LevellingNegativeCapacity,
    LevellingDependencyCycle,
    LevellingBookingExceedsCapacity,
    EffortRemainingMissing,
    EffortOverPlan,
    EffortLeftOnCompleted,
)


def register_resources_rules() -> None:
    """Register every resources rule under the ``resources`` rule set.

    Idempotent: the registry keys on ``rule_id``, so calling this twice (module
    startup plus a test fixture) leaves one copy of each rule.
    """
    for rule_cls in RESOURCES_RULES:
        rule_registry.register(rule_cls(), [RESOURCES_RULE_SET])
    logger.debug("Registered %d resources validation rules", len(RESOURCES_RULES))


__all__ = [
    "RESOURCES_RULES",
    "RESOURCES_RULE_SET",
    "AssignmentActivityMissing",
    "AssignmentOutsideActivityWindow",
    "AssignmentTargetAmbiguous",
    "EffortLeftOnCompleted",
    "EffortOverPlan",
    "EffortRemainingMissing",
    "LevellingBookingExceedsCapacity",
    "LevellingDependencyCycle",
    "LevellingNegativeCapacity",
    "register_resources_rules",
]
