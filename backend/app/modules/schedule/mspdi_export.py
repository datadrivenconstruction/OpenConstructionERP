# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Export a schedule to Microsoft Project XML (MSPDI).

Pure builder: it takes plain activity / predecessor records and returns an
MSPDI XML string. No database, no ORM, no FastAPI - so it is unit-testable on
any Python and round-trips with :mod:`mspdi_import` (same minutes-per-day, constraint and
relationship code maps, lag unit of tenths-of-a-minute, calendars, baseline 0).

The document carries the standard MSP default namespace
``http://schemas.microsoft.com/project`` so Microsoft Project, the importer
here, and other MSPDI-aware tools all read it back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element, SubElement, tostring

MSP_NS = "http://schemas.microsoft.com/project"

# Hours in an MSP working day. Mirrors ``_parse_msp_duration_to_days``.
HOURS_PER_DAY = 8

# Our constraint enum -> MSP ConstraintType code (reverse of the import map).
_CONSTRAINT_TO_MSP: dict[str, str] = {
    "as_soon_as_possible": "0",
    "must_start_on": "1",
    "must_finish_on": "2",
    "start_no_earlier": "3",
    "start_no_later": "4",
    "finish_no_earlier": "5",
    "finish_no_later": "6",
    "as_late_as_possible": "7",
}
# Our relationship type -> MSP link Type code (reverse of the import map).
_REL_TO_MSP: dict[str, str] = {"FF": "0", "FS": "1", "SF": "2", "SS": "3"}


@dataclass
class MspdiActivity:
    """One task in the export, already mapped to integer MSP UIDs."""

    uid: int
    name: str
    start_date: str  # YYYY-MM-DD (or ISO datetime; only the date is used)
    end_date: str
    duration_days: int
    progress_pct: float = 0.0
    activity_type: str = "task"  # task | milestone | summary
    wbs_code: str = ""
    outline_level: int = 1
    constraint_type: str | None = None
    constraint_date: str | None = None
    calendar_uid: int | None = None
    actual_start: str | None = None
    actual_end: str | None = None
    is_critical: bool = False
    total_float_days: int | None = None
    baseline_start: str | None = None
    baseline_end: str | None = None
    baseline_duration_days: int | None = None
    is_critical: bool = False
    notes: str = ""
    cost: str | None = None
    actual_start: str | None = None
    actual_end: str | None = None
    #: Exact working minutes; wins over ``duration_days`` when set.
    duration_minutes: float | None = None
    assignments: Sequence[MspdiAssignmentOut] = ()


@dataclass
class MspdiResourceOut:
    """A resource row; ``type`` is ours (labor, material, cost, equipment)."""

    uid: int
    name: str
    type: str = "labor"
    max_units: float | None = None
    standard_rate: str | None = None


@dataclass
class MspdiAssignmentOut:
    resource_uid: int
    units: float = 1.0
    work_minutes: float | None = None
    cost: str | None = None


@dataclass
class MspdiCalendar:
    """A base working calendar: weekdays Mon=0..Sun=6 and non-working dates."""

    uid: int
    name: str
    work_days: Sequence[int] = (0, 1, 2, 3, 4)
    holidays: Sequence[str] = ()
    #: None follows the project's working day.
    hours_per_day: float | None = None


def shifts(hours_per_day: float) -> list[tuple[str, str]]:
    """Working periods of one day: from 08:00, with a 12:00-13:00 break once the day passes 4 hours."""
    minutes = max(0, min(round(hours_per_day * 60), 15 * 60))
    if minutes <= 240:
        spans = [(480, 480 + minutes)]
    else:
        spans = [(480, 720), (780, 780 + minutes - 240)]
    return [(f"{s // 60:02d}:{s % 60:02d}:00", f"{f // 60:02d}:{f % 60:02d}:00") for s, f in spans if f > s]


#: Child order the MSPDI schema (mspdi_pj12.xsd) requires, for the elements this writer emits.
_ORDER: dict[str, list[str]] = {
    "Project": [
        "SaveVersion", "UID", "Name", "Title", "CurrencyCode", "CalendarUID", "DefaultStartTime",
        "DefaultFinishTime", "MinutesPerDay", "MinutesPerWeek", "DurationFormat", "Calendars", "Tasks",
        "Resources", "Assignments",
    ],
    "Task": [
        "UID", "ID", "Name", "Type", "IsNull", "WBS", "OutlineLevel", "Start", "Finish", "Duration",
        "DurationFormat", "Work", "Milestone", "Summary", "PercentComplete", "Cost", "ActualStart", "ActualFinish",
        "ConstraintType", "CalendarUID", "ConstraintDate", "Notes", "PredecessorLink", "Baseline",
    ],
    "Resource": ["UID", "ID", "Name", "Type", "IsNull", "MaxUnits", "StandardRate", "Cost", "CalendarUID", "Notes"],
    "Assignment": ["UID", "TaskUID", "ResourceUID", "Cost", "Units", "Work"],
}  # fmt: skip


def _in_schema_order(parent: Element) -> None:
    order = _ORDER.get(parent.tag)
    if order is not None:
        rank = {name: i for i, name in enumerate(order)}
        parent[:] = sorted(parent, key=lambda el: rank.get(el.tag, len(order)))
    for child in parent:
        _in_schema_order(child)


@dataclass
class MspdiPredecessor:
    """A predecessor link pointing at an earlier task's UID."""

    predecessor_uid: int
    relationship_type: str = "FS"
    lag_days: int = 0
    lag_elapsed: bool = False


@dataclass
class MspdiProject:
    """The whole export payload."""

    name: str
    activities: Sequence[MspdiActivity] = field(default_factory=list)
    # successor UID -> its predecessor links.
    predecessors_by_uid: Mapping[int, Sequence[MspdiPredecessor]] = field(default_factory=dict)
    hours_per_day: float = HOURS_PER_DAY
    calendars: Sequence[MspdiCalendar] = field(default_factory=list)
    project_calendar_uid: int | None = None
    resources: Sequence[MspdiResourceOut] = field(default_factory=list)
    #: ISO 4217 code; the schema requires it, so it is written whenever it is known.
    currency: str = ""


# Our resource type -> MSP resource Type (0 material, 1 work, 2 cost).
_RES_TO_MSP: dict[str, str] = {"material": "0", "cost": "2"}


def _minutes_duration(minutes: float) -> str:
    total = round(max(0.0, float(minutes)))
    return f"PT{total // 60}H{total % 60}M0S"


def _at(date_str: str | None, time: str) -> str:
    day = (date_str or "")[:10]
    return f"{day}T{time}" if day else ""


def _msp_datetime(date_str: str, hour: int) -> str:
    """Normalise a ``YYYY-MM-DD`` (or ISO datetime) to MSP ``...T08:00:00``."""
    day = (date_str or "")[:10]
    if not day:
        return ""
    return f"{day}T{hour:02d}:00:00"


def _msp_duration(duration_days: int, hours_per_day: float = HOURS_PER_DAY) -> str:
    """Render whole days as an MSP ISO-8601 duration on the project's working day."""
    minutes = round(max(0, int(duration_days)) * hours_per_day * 60)
    return f"PT{minutes // 60}H{minutes % 60}M0S"


def _percent(progress_pct: float) -> str:
    try:
        pct = round(float(progress_pct))
    except (TypeError, ValueError):
        pct = 0
    return str(max(0, min(100, pct)))


# Python weekday (Mon=0) -> MSP DayType (Sun=1..Sat=7).
_WEEKDAY_TO_MSP = {6: "1", 0: "2", 1: "3", 2: "4", 3: "5", 4: "6", 5: "7"}


def _calendars(parent: Element, calendars: Sequence[MspdiCalendar], hours_per_day: float = HOURS_PER_DAY) -> None:
    for cal in calendars:
        cal_el = SubElement(parent, "Calendar")
        SubElement(cal_el, "UID").text = str(cal.uid)
        SubElement(cal_el, "Name").text = cal.name or f"Calendar {cal.uid}"
        SubElement(cal_el, "IsBaseCalendar").text = "1"
        week_el = SubElement(cal_el, "WeekDays")
        working = set(cal.work_days)
        periods = shifts(cal.hours_per_day if cal.hours_per_day is not None else hours_per_day)
        for weekday in range(7):
            day_el = SubElement(week_el, "WeekDay")
            SubElement(day_el, "DayType").text = _WEEKDAY_TO_MSP[weekday]
            SubElement(day_el, "DayWorking").text = "1" if weekday in working else "0"
            if weekday in working and periods:
                times_el = SubElement(day_el, "WorkingTimes")
                for start, finish in periods:
                    time_el = SubElement(times_el, "WorkingTime")
                    SubElement(time_el, "FromTime").text = start
                    SubElement(time_el, "ToTime").text = finish
        for holiday in cal.holidays:
            day = (holiday or "")[:10]
            if not day:
                continue
            exc_el = SubElement(week_el, "WeekDay")
            SubElement(exc_el, "DayType").text = "0"
            SubElement(exc_el, "DayWorking").text = "0"
            period = SubElement(exc_el, "TimePeriod")
            SubElement(period, "FromDate").text = f"{day}T00:00:00"
            SubElement(period, "ToDate").text = f"{day}T23:59:00"


def build_mspdi_xml(project: MspdiProject) -> str:
    """Build an MSPDI XML document string from a project payload."""
    root = Element("Project")
    # Default namespace as a literal attribute - re-parsing applies it to every
    # unprefixed child, which is exactly what MSP-aware readers expect.
    root.set("xmlns", MSP_NS)
    SubElement(root, "SaveVersion").text = "14"
    SubElement(root, "Name").text = project.name or "Schedule"
    if project.currency:
        SubElement(root, "CurrencyCode").text = project.currency
    day_periods = shifts(project.hours_per_day)
    if day_periods:
        SubElement(root, "DefaultStartTime").text = day_periods[0][0]
        SubElement(root, "DefaultFinishTime").text = day_periods[-1][1]
    finish_of = {c.uid: shifts(c.hours_per_day or project.hours_per_day) for c in project.calendars}
    SubElement(root, "Title").text = project.name or "Schedule"
    # Minutes-based duration math; 7 == "days" display format in MSP.
    SubElement(root, "DurationFormat").text = "7"
    minutes_per_day = round(project.hours_per_day * 60)
    tenths_per_day = minutes_per_day * 10
    SubElement(root, "MinutesPerDay").text = str(minutes_per_day)
    SubElement(root, "MinutesPerWeek").text = str(minutes_per_day * 5)
    if project.project_calendar_uid is not None:
        SubElement(root, "CalendarUID").text = str(project.project_calendar_uid)
    if project.calendars:
        _calendars(SubElement(root, "Calendars"), project.calendars, project.hours_per_day)

    tasks_el = SubElement(root, "Tasks")
    for order, act in enumerate(project.activities, start=1):
        task_el = SubElement(tasks_el, "Task")
        SubElement(task_el, "UID").text = str(act.uid)
        SubElement(task_el, "ID").text = str(order)
        SubElement(task_el, "Name").text = act.name or ""
        SubElement(task_el, "OutlineLevel").text = str(max(1, act.outline_level))
        if act.wbs_code:
            SubElement(task_el, "WBS").text = act.wbs_code
        is_milestone = act.activity_type == "milestone" or act.duration_days <= 0
        is_summary = act.activity_type == "summary"
        SubElement(task_el, "Type").text = "1"  # fixed duration
        SubElement(task_el, "Start").text = _msp_datetime(act.start_date, 8)
        own = finish_of.get(act.calendar_uid or project.project_calendar_uid or -1) or day_periods
        day_start, day_end = (own[0][0], own[-1][1]) if own else ("08:00:00", "17:00:00")
        SubElement(task_el, "Finish").text = _at(act.end_date, day_end)
        SubElement(task_el, "Duration").text = (
            _minutes_duration(act.duration_minutes)
            if act.duration_minutes is not None
            else _msp_duration(act.duration_days, project.hours_per_day)
        )
        SubElement(task_el, "DurationFormat").text = "7"
        if act.actual_start:
            SubElement(task_el, "ActualStart").text = _msp_datetime(act.actual_start, 8)
        if act.actual_end:
            SubElement(task_el, "ActualFinish").text = _msp_datetime(act.actual_end, 17)
        SubElement(task_el, "PercentComplete").text = _percent(act.progress_pct)
        if act.total_float_days is not None:
            # TotalSlack is in tenths of a minute, like LinkLag.
            SubElement(task_el, "TotalSlack").text = str(round(act.total_float_days * project.hours_per_day * 600))
        SubElement(task_el, "Critical").text = "1" if act.is_critical else "0"
        SubElement(task_el, "Milestone").text = "1" if is_milestone else "0"
        SubElement(task_el, "Summary").text = "1" if is_summary else "0"
        SubElement(task_el, "Critical").text = "1" if act.is_critical else "0"

        if act.notes:
            SubElement(task_el, "Notes").text = act.notes
        if act.cost:
            SubElement(task_el, "Cost").text = act.cost
        if act.actual_start:
            SubElement(task_el, "ActualStart").text = _msp_datetime(act.actual_start, 8)
        if act.actual_end:
            SubElement(task_el, "ActualFinish").text = _at(act.actual_end, day_end)
        if act.calendar_uid is not None:
            SubElement(task_el, "CalendarUID").text = str(act.calendar_uid)

        msp_constraint = _CONSTRAINT_TO_MSP.get(act.constraint_type or "")
        if msp_constraint is not None:
            SubElement(task_el, "ConstraintType").text = msp_constraint
            if act.constraint_date:
                SubElement(task_el, "ConstraintDate").text = _msp_datetime(act.constraint_date, 8)

        for link in project.predecessors_by_uid.get(act.uid, []):
            link_el = SubElement(task_el, "PredecessorLink")
            SubElement(link_el, "PredecessorUID").text = str(link.predecessor_uid)
            SubElement(link_el, "Type").text = _REL_TO_MSP.get(link.relationship_type, "1")
            # Elapsed lag: 24-hour days as format 8 ("ed"); working lag in project days.
            per_day = 24 * 60 * 10 if link.lag_elapsed else tenths_per_day
            SubElement(link_el, "LinkLag").text = str(int(link.lag_days) * per_day)
            SubElement(link_el, "LagFormat").text = "8" if link.lag_elapsed else "7"

        if act.baseline_start and act.baseline_end:
            bl_el = SubElement(task_el, "Baseline")
            SubElement(bl_el, "Number").text = "0"
            SubElement(bl_el, "Start").text = _msp_datetime(act.baseline_start, 8)
            SubElement(bl_el, "Finish").text = _at(act.baseline_end, day_end)
            if act.baseline_duration_days is not None:
                SubElement(bl_el, "Duration").text = _msp_duration(act.baseline_duration_days, project.hours_per_day)

    if project.resources:
        res_root = SubElement(root, "Resources")
        for res in project.resources:
            res_el = SubElement(res_root, "Resource")
            SubElement(res_el, "UID").text = str(res.uid)
            SubElement(res_el, "ID").text = str(res.uid)
            SubElement(res_el, "Name").text = res.name
            SubElement(res_el, "Type").text = _RES_TO_MSP.get(res.type, "1")
            if res.max_units is not None:
                SubElement(res_el, "MaxUnits").text = f"{res.max_units:g}"
            if res.standard_rate:
                SubElement(res_el, "StandardRate").text = res.standard_rate
    asg_rows = [(act.uid, a) for act in project.activities for a in act.assignments]
    if asg_rows:
        asg_root = SubElement(root, "Assignments")
        for n, (task_uid, a) in enumerate(asg_rows, start=1):
            asg_el = SubElement(asg_root, "Assignment")
            SubElement(asg_el, "UID").text = str(n)
            SubElement(asg_el, "TaskUID").text = str(task_uid)
            SubElement(asg_el, "ResourceUID").text = str(a.resource_uid)
            SubElement(asg_el, "Units").text = f"{a.units:g}"
            if a.work_minutes is not None:
                SubElement(asg_el, "Work").text = _minutes_duration(a.work_minutes)
            if a.cost:
                SubElement(asg_el, "Cost").text = a.cost

    _in_schema_order(root)
    body = tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body
