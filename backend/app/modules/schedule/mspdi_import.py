# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read a Microsoft Project XML (MSPDI) file into plain records.

Pure reader: bytes in, :class:`MspdiDocument` out. No database, no ORM, no
FastAPI, so the preview, the apply step and the round-trip tests all read a
file the same way. It is the inverse of :mod:`mspdi_export`.

What is read: tasks (UID, name, WBS, outline level -> parent, start, finish,
duration on the file's own minutes-per-day, percent complete, summary and
milestone flags, constraint, calendar, baseline 0, notes, cost, actual dates),
predecessor links (type and lag), calendars (working weekdays and non-working
exception dates), resources and their assignments to tasks.

Nothing is invented. A task without dates keeps empty dates and is reported;
a problem the planner has to see becomes an :class:`MspdiIssue` that the
``schedule_mspdi_import`` validation rules turn into the preview report.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # noqa: S405 - element types only; parsing goes through defusedxml
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import defusedxml.ElementTree as safe_ET
from defusedxml.common import DefusedXmlException

#: MSP link ``Type`` code -> our relationship type.
LINK_TYPES: dict[str, str] = {"0": "FF", "1": "FS", "2": "SF", "3": "SS"}
#: MSP ``ConstraintType`` code -> our constraint name.
CONSTRAINT_TYPES: dict[str, str] = {
    "0": "as_soon_as_possible",
    "1": "must_start_on",
    "2": "must_finish_on",
    "3": "start_no_earlier",
    "4": "start_no_later",
    "5": "finish_no_earlier",
    "6": "finish_no_later",
    "7": "as_late_as_possible",
}
DEFAULT_MINUTES_PER_DAY = 480
# MSPDI duration formats of elapsed units (em, eh, ed, ew, emo, e%), plain and estimated.
ELAPSED_LAG_FORMATS = frozenset({4, 6, 8, 10, 12, 20, 36, 38, 40, 42, 44, 52})
ELAPSED_TENTHS_PER_DAY = 24 * 60 * 10
#: MSP ``DayType`` 1..7 is Sunday..Saturday; ours is Python's Monday=0..Sunday=6.
_MSP_DAY_TO_WEEKDAY: dict[str, int] = {"1": 6, "2": 0, "3": 1, "4": 2, "5": 3, "6": 4, "7": 5}
#: Exception ranges longer than this are not expanded into single dates.
_MAX_HOLIDAYS = 730
_DURATION = re.compile(
    r"^-?P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$"
)

ERROR = "error"
WARNING = "warning"


class MspdiReadError(ValueError):
    """The file cannot be read as MSPDI at all (``code`` says why)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


@dataclass
class MspdiIssue:
    """One problem found while reading; ``ref`` is a task UID or ``calendar:<uid>``."""

    code: str
    severity: str
    ref: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class MspdiTask:
    uid: str
    name: str
    wbs: str = ""
    outline_level: int = 1
    parent_uid: str | None = None
    start: str = ""
    finish: str = ""
    duration_days: int | None = None
    percent_complete: float = 0.0
    activity_type: str = "task"
    constraint_type: str | None = None
    constraint_date: str | None = None
    calendar_uid: str | None = None
    actual_start: str | None = None
    actual_finish: str | None = None
    is_critical: bool = False
    total_float_days: int | None = None
    baseline_start: str | None = None
    baseline_finish: str | None = None
    baseline_duration_days: int | None = None
    order: int = 0
    notes: str = ""
    cost: str | None = None
    actual_start: str | None = None
    actual_finish: str | None = None
    #: Exact working minutes when they are not a whole number of file days.
    duration_minutes: float | None = None


#: MSP resource ``Type`` code -> our resource type (the one ``boq_followup`` counts).
RESOURCE_TYPES: dict[str, str] = {"0": "material", "1": "labor", "2": "cost"}


@dataclass
class MspdiResource:
    uid: str
    name: str
    type: str = "labor"
    max_units: float | None = None
    standard_rate: str | None = None


@dataclass
class MspdiAssignment:
    task_uid: str
    resource_uid: str
    units: float = 1.0
    work_minutes: float | None = None
    cost: str | None = None


@dataclass
class MspdiLink:
    predecessor_uid: str
    successor_uid: str
    relationship_type: str = "FS"
    lag_days: int = 0
    lag_elapsed: bool = False


@dataclass
class MspdiCalendarRecord:
    uid: str
    name: str
    work_days: list[int] = field(default_factory=list)
    holidays: list[str] = field(default_factory=list)
    hours_per_day: float = 8.0
    is_base: bool = True


@dataclass
class MspdiDocument:
    name: str = ""
    minutes_per_day: int = DEFAULT_MINUTES_PER_DAY
    project_calendar_uid: str | None = None
    tasks: list[MspdiTask] = field(default_factory=list)
    links: list[MspdiLink] = field(default_factory=list)
    calendars: list[MspdiCalendarRecord] = field(default_factory=list)
    resources: list[MspdiResource] = field(default_factory=list)
    assignments: list[MspdiAssignment] = field(default_factory=list)
    issues: list[MspdiIssue] = field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return any(i.severity == ERROR for i in self.issues)

    def validation_payload(self) -> dict[str, Any]:
        """The ``{"issues": [...]}`` payload the ``schedule_mspdi_import`` rules read."""
        names = {t.uid: t.name for t in self.tasks}
        return {
            "issues": [
                {"code": i.code, "severity": i.severity, "ref": i.ref, "name": names.get(i.ref, ""), **i.params}
                for i in self.issues
            ]
        }


class _Reader:
    def __init__(self, root: ET.Element) -> None:
        self.ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""

    def find(self, parent: ET.Element, tag: str) -> ET.Element | None:
        found = parent.find(f"{self.ns}{tag}")
        return found if found is not None else parent.find(tag)

    def findall(self, parent: ET.Element, tag: str) -> list[ET.Element]:
        return parent.findall(f"{self.ns}{tag}") or parent.findall(tag)

    def text(self, parent: ET.Element, tag: str) -> str:
        el = self.find(parent, tag)
        return (el.text or "").strip() if el is not None else ""


def _minutes(value: str) -> float | None:
    """Minutes in an ISO-8601 MSP duration (``PT40H0M0S``, ``P5DT0H``), or None."""
    m = _DURATION.match(value.strip()) if value else None
    if not m:
        return None
    d, h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    total = d * 24 * 60 + h * 60 + mi + s / 60
    return -total if value.strip().startswith("-") else total


def _float_days(value: str, minutes_per_day: float) -> int | None:
    """TotalSlack arrives in tenths of a minute; ``None`` when absent or not a number."""
    if not value:
        return None
    try:
        return round(float(value) / (10 * minutes_per_day))
    except ValueError:
        return None


def _days(value: str, minutes_per_day: int) -> int | None:
    total = _minutes(value)
    if total is None:
        return None
    if total <= 0:
        return 0
    # Half-up, and never 0 for real work: a 4 h task is 1 day, not a milestone.
    return max(1, int(total / minutes_per_day + 0.5))


def _round_half_away(value: float) -> int:
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def _day(value: str) -> str:
    """``YYYY-MM-DD`` of an MSP datetime, or "" when it is not a date."""
    head = (value or "")[:10]
    try:
        return date.fromisoformat(head).isoformat()
    except ValueError:
        return ""


def _int(value: str, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _read_calendars(
    r: _Reader, root: ET.Element, minutes_per_day: int, issues: list[MspdiIssue]
) -> list[MspdiCalendarRecord]:
    out: list[MspdiCalendarRecord] = []
    cals_el = r.find(root, "Calendars")
    if cals_el is None:
        return out
    for cal_el in r.findall(cals_el, "Calendar"):
        uid = r.text(cal_el, "UID")
        if not uid:
            continue
        work: set[int] = set()
        holidays: list[str] = []
        stated = False
        day_hours: list[float] = []
        week_el = r.find(cal_el, "WeekDays")
        for wd in r.findall(week_el, "WeekDay") if week_el is not None else []:
            day_type = r.text(wd, "DayType")
            working = r.text(wd, "DayWorking") == "1"
            if day_type in _MSP_DAY_TO_WEEKDAY:
                stated = True
                if working:
                    work.add(_MSP_DAY_TO_WEEKDAY[day_type])
                    day_hours.append(_working_hours(r, wd))
            elif day_type == "0" and not working:
                period = r.find(wd, "TimePeriod")
                start = _day(r.text(period, "FromDate")) if period is not None else ""
                end = _day(r.text(period, "ToDate")) if period is not None else ""
                if start:
                    d0, d1 = date.fromisoformat(start), date.fromisoformat(end or start)
                    while d0 <= d1 and len(holidays) < _MAX_HOLIDAYS:
                        holidays.append(d0.isoformat())
                        d0 += timedelta(days=1)
        # A derived calendar that states no weekdays inherits its base; Mon-Fri stands in.
        work_days = sorted(work) if stated else [0, 1, 2, 3, 4]
        if stated and not work_days:
            issues.append(MspdiIssue("calendar_no_work_days", WARNING, f"calendar:{uid}", {"calendar": uid}))
        out.append(
            MspdiCalendarRecord(
                uid=uid,
                name=r.text(cal_el, "Name") or f"Calendar {uid}",
                work_days=work_days,
                holidays=sorted(set(holidays)),
                hours_per_day=max(day_hours) if any(day_hours) else round(minutes_per_day / 60, 2),
                is_base=r.text(cal_el, "IsBaseCalendar") != "0",
            )
        )
    return out


def _working_hours(r: _Reader, weekday: ET.Element) -> float:
    """Hours in a weekday's WorkingTimes (0 when it states none)."""
    total = 0
    times = r.find(weekday, "WorkingTimes")
    for wt in r.findall(times, "WorkingTime") if times is not None else []:
        start, finish = r.text(wt, "FromTime")[:5], r.text(wt, "ToTime")[:5]
        if len(start) == 5 and len(finish) == 5 and start[2] == finish[2] == ":":
            s_min = int(start[:2]) * 60 + int(start[3:])
            f_min = int(finish[:2]) * 60 + int(finish[3:])
            total += (f_min if f_min > s_min else f_min + 1440) - s_min
    return round(total / 60, 2)


def parse_mspdi(raw: bytes) -> MspdiDocument:
    """Read an MSPDI file. Raises :class:`MspdiReadError` when it is not one.

    Parsed from bytes on purpose: MSPDI states its encoding in the XML
    declaration and ElementTree honours it only for bytes.
    """
    try:
        root = safe_ET.fromstring(raw)
    except DefusedXmlException as exc:
        raise MspdiReadError("rejected", "XML rejected for security reasons") from exc
    except ET.ParseError as exc:
        raise MspdiReadError("invalid_xml", f"Invalid XML: {exc}") from exc

    r = _Reader(root)
    tasks_el = r.find(root, "Tasks")
    task_els = r.findall(tasks_el, "Task") if tasks_el is not None else []
    if not task_els:
        raise MspdiReadError("no_tasks", "No Task elements found in MSP XML")

    minutes_per_day = _int(r.text(root, "MinutesPerDay"), DEFAULT_MINUTES_PER_DAY) or DEFAULT_MINUTES_PER_DAY
    doc = MspdiDocument(
        name=r.text(root, "Name") or r.text(root, "Title"),
        minutes_per_day=minutes_per_day,
        project_calendar_uid=r.text(root, "CalendarUID") or None,
    )
    doc.calendars = _read_calendars(r, root, minutes_per_day, doc.issues)
    calendar_uids = {c.uid for c in doc.calendars}

    seen: set[str] = set()
    stack: list[tuple[int, str]] = []  # (outline level, uid) of the open ancestors
    raw_links: list[tuple[str, ET.Element]] = []
    for order, el in enumerate(task_els):
        uid = r.text(el, "UID")
        name = r.text(el, "Name")
        level = _int(r.text(el, "OutlineLevel"), 1)
        if uid == "0" or level == 0 or not uid or r.text(el, "IsNull") == "1":
            continue  # the project summary row, or an empty placeholder row
        if not name:
            # Kept, so its children and links stay where they were.
            name = f"Task {uid}"
            doc.issues.append(MspdiIssue("unnamed_task", WARNING, uid, {"name": name}))
        if uid in seen:
            doc.issues.append(MspdiIssue("duplicate_uid", ERROR, uid, {"name": name}))
            continue
        seen.add(uid)

        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1] if stack else None
        if level > (stack[-1][0] if stack else 0) + 1:
            doc.issues.append(MspdiIssue("outline_gap", WARNING, uid, {"level": level}))
        stack.append((level, uid))

        start, finish = _day(r.text(el, "Start")), _day(r.text(el, "Finish"))
        if not start or not finish:
            doc.issues.append(MspdiIssue("missing_dates", ERROR, uid))
        elif finish < start:
            doc.issues.append(MspdiIssue("finish_before_start", ERROR, uid, {"start": start, "finish": finish}))

        pct_text = r.text(el, "PercentComplete")
        pct = float(_int(pct_text, 0)) if pct_text else 0.0
        if not 0.0 <= pct <= 100.0:
            doc.issues.append(MspdiIssue("percent_out_of_range", WARNING, uid, {"value": pct_text}))
            pct = min(100.0, max(0.0, pct))

        duration_text = r.text(el, "Duration")
        duration = _days(duration_text, minutes_per_day) if duration_text else None
        if r.text(el, "Summary") == "1":
            kind = "summary"
        elif r.text(el, "Milestone") == "1" or (duration == 0 and duration_text):
            kind = "milestone"
        else:
            kind = "task"

        cal = r.text(el, "CalendarUID")
        minutes = _minutes(duration_text) if duration_text else None
        task = MspdiTask(
            uid=uid,
            name=name,
            wbs=r.text(el, "WBS"),
            outline_level=level,
            parent_uid=parent,
            start=start,
            finish=finish,
            duration_days=duration,
            percent_complete=pct,
            activity_type=kind,
            constraint_type=CONSTRAINT_TYPES.get(r.text(el, "ConstraintType")),
            constraint_date=_day(r.text(el, "ConstraintDate")) or None,
            calendar_uid=cal if cal in calendar_uids else None,
            order=order,
            notes=r.text(el, "Notes"),
            cost=_money(r.text(el, "Cost")),
            actual_start=_day(r.text(el, "ActualStart")) or None,
            actual_finish=_day(r.text(el, "ActualFinish")) or None,
            duration_minutes=minutes if minutes and minutes > 0 and minutes % minutes_per_day else None,
            is_critical=r.text(el, "Critical") == "1",
            total_float_days=_float_days(r.text(el, "TotalSlack"), minutes_per_day),
        )
        for bl in r.findall(el, "Baseline"):
            if r.text(bl, "Number") in ("", "0"):
                task.baseline_start = _day(r.text(bl, "Start")) or None
                task.baseline_finish = _day(r.text(bl, "Finish")) or None
                bl_dur = r.text(bl, "Duration")
                task.baseline_duration_days = _days(bl_dur, minutes_per_day) if bl_dur else None
        doc.tasks.append(task)
        raw_links.extend((uid, link_el) for link_el in r.findall(el, "PredecessorLink"))

    linked: set[tuple[str, str]] = set()
    for succ, link_el in raw_links:
        pred = r.text(link_el, "PredecessorUID")
        if pred == succ:
            doc.issues.append(MspdiIssue("self_link", WARNING, succ))
            continue
        if pred not in seen:
            doc.issues.append(MspdiIssue("dangling_link", WARNING, succ, {"predecessor": pred}))
            continue
        if (pred, succ) in linked:
            doc.issues.append(MspdiIssue("duplicate_link", WARNING, succ, {"predecessor": pred}))
            continue
        linked.add((pred, succ))
        type_code = r.text(link_el, "Type") or "1"
        if type_code not in LINK_TYPES:
            doc.issues.append(MspdiIssue("unknown_link_type", WARNING, succ, {"type": type_code}))
        # LinkLag is in tenths of a minute: working minutes, or elapsed (24 h) minutes
        # when LagFormat is an elapsed unit.
        lag_tenths = _int(r.text(link_el, "LinkLag"), 0)
        elapsed = _int(r.text(link_el, "LagFormat"), 7) in ELAPSED_LAG_FORMATS
        per_day = ELAPSED_TENTHS_PER_DAY if elapsed else 10 * minutes_per_day
        lag_days = _round_half_away(lag_tenths / per_day)
        doc.links.append(
            MspdiLink(
                predecessor_uid=pred,
                successor_uid=succ,
                relationship_type=LINK_TYPES.get(type_code, "FS"),
                lag_days=lag_days,
                lag_elapsed=elapsed and lag_days != 0,
            )
        )
    _read_resources(r, root, doc, seen)
    return doc


def _money(value: str) -> str | None:
    """MSP currency amount as a decimal string, None when absent or zero."""
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return None
    return value.strip() if amount else None


def _float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _read_resources(r: _Reader, root: ET.Element, doc: MspdiDocument, task_uids: set[str]) -> None:
    res_el = r.find(root, "Resources")
    for el in r.findall(res_el, "Resource") if res_el is not None else []:
        uid = r.text(el, "UID")
        name = r.text(el, "Name")
        if not uid or uid == "0" or r.text(el, "IsNull") == "1":
            continue
        if not name:
            name = f"Resource {uid}"
            doc.issues.append(MspdiIssue("unnamed_resource", WARNING, f"resource:{uid}", {"name": name}))
        doc.resources.append(
            MspdiResource(
                uid=uid,
                name=name,
                type=RESOURCE_TYPES.get(r.text(el, "Type") or "1", "labor"),
                max_units=_float(r.text(el, "MaxUnits")),
                standard_rate=r.text(el, "StandardRate") or None,
            )
        )
    known = {res.uid for res in doc.resources}
    asg_el = r.find(root, "Assignments")
    for el in r.findall(asg_el, "Assignment") if asg_el is not None else []:
        task_uid, res_uid = r.text(el, "TaskUID"), r.text(el, "ResourceUID")
        if res_uid in ("", "-65535"):
            continue  # MSP's placeholder for a task with no resource
        if task_uid not in task_uids or res_uid not in known:
            doc.issues.append(MspdiIssue("dangling_assignment", WARNING, task_uid or "?", {"resource": res_uid}))
            continue
        work = r.text(el, "Work")
        units = _float(r.text(el, "Units"))
        doc.assignments.append(
            MspdiAssignment(
                task_uid=task_uid,
                resource_uid=res_uid,
                units=1.0 if units is None else units,
                work_minutes=_minutes(work) if work else None,
                cost=_money(r.text(el, "Cost")),
            )
        )
