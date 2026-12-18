# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The i18n keys an action sends to the dock, with their English text.

Every key the backend puts on a proposal - its title, field labels, enum
option labels, notes, undo hints and error messages - is declared here once,
with the English the dock falls back to. The dock translates by key; the
English is only the fallback, so a key missing from a locale still reads.
``all_keys()`` is what the i18n phase adds to ``en.ts``, and a unit test holds
every key an action can emit to this table.
"""

from __future__ import annotations

TITLE_PREFIX = "erp_chat.action.type."
FIELD_PREFIX = "erp_chat.action.field."
OPTION_PREFIX = "erp_chat.action.option."
NOTE_PREFIX = "erp_chat.action.note."
REVERT_HINT_PREFIX = "erp_chat.action.revert_hint."
ERROR_PREFIX = "erp_chat.action.error."
FIELD_ERROR_PREFIX = "erp_chat.action.field_error."
BLOCKED_PREFIX = "erp_chat.action.blocked."

TITLES: dict[str, str] = {
    "boq.add_position": "Add BOQ position",
    "boq.update_position": "Change BOQ position",
    "boq.add_resources": "Add resources to BOQ position",
    "task.create": "Create task",
    "rfi.create": "Create RFI",
    "risk.create": "Log risk",
    "punch.create_item": "Add punch item",
    "schedule.update_progress": "Update schedule progress",
    "schedule.shift_activity": "Move schedule activity",
    "takeoff.add_measurement": "Add takeoff measurement",
    "boq.model_pricing": "Bill lines from model",
    "schedule.add_link": "Link schedule activities",
    "boq.add_markup": "Add markup to BOQ",
    "changeorder.draft": "Draft change order",
    "bim.sum_to_boq": "Add BIM quantity to BOQ",
    "dwg.count_blocks": "Count drawing blocks into BOQ",
    "takeoff.propose_shapes": "Add measured shapes",
    "takeoff.draw_area": "Draw areas",
    "takeoff.draw_polyline": "Draw lengths",
    "takeoff.place_counts": "Place count markers",
    "takeoff.set_page_scale": "Set drawing scale",
    "assembly.create": "Create assembly",
    "ai_settings.update": "Change AI settings",
}

FIELDS: dict[str, str] = {
    # boq.update_position, boq.add_resources
    "resources": "Resources",
    "price_source": "Price source",
    # boq.model_pricing
    "lines": "Lines",
    "priced_lines": "Priced lines",
    "coverage": "Elements priced",
    # takeoff.add_measurement
    "sheet": "Sheet",
    "page": "Page",
    "measurement_type": "Measurement",
    "group_name": "Group",
    "measured_value": "Measured value",
    "count_value": "Count",
    "depth": "Depth",
    "is_deduction": "Opening deduction",
    "annotation": "Label",
    "name": "Name",
    "description": "Description",
    "quantity": "Quantity",
    "unit": "Unit",
    "unit_rate": "Unit rate",
    "total": "Total",
    "ordinal": "Position number",
    "section": "Section",
    "title": "Title",
    "task_type": "Type",
    "priority": "Priority",
    "due_date": "Due date",
    "assignee": "Assignee",
    # rfi.create
    "subject": "Subject",
    "question": "Question",
    "discipline": "Discipline",
    "response_due_date": "Response due date",
    "cost_impact": "Cost impact",
    "cost_impact_value": "Cost exposure",
    "schedule_impact": "Schedule impact",
    "schedule_impact_days": "Schedule slip (days)",
    # risk.create
    "category": "Category",
    "probability": "Probability",
    "impact_severity": "Impact",
    "impact_cost": "Cost if it occurs",
    "impact_schedule_days": "Delay if it occurs (days)",
    "owner": "Risk owner",
    "mitigation_strategy": "Mitigation",
    # punch.create_item
    "trade": "Trade",
    "rework_cost": "Rework cost",
    # schedule.update_progress
    "progress": "Progress",
    # schedule.shift_activity
    "start_date": "Start",
    "end_date": "Finish",
    # schedule.add_link
    "predecessor": "First",
    "successor": "Then",
    "relationship_type": "Link type",
    "lag_days": "Lag (days)",
    # boq.add_markup
    "markup_name": "Markup name",
    "markup_category": "Category",
    "markup_percentage": "Rate",
    "markup_apply_to": "Applies to",
    # changeorder.draft
    "co_reason": "Reason",
    "co_lines": "Changes",
    # bim.sum_to_boq, dwg.count_blocks
    "model": "Model",
    "element_filter": "Elements",
    "element_count": "Matched elements",
    "quantity_kind": "Quantity",
    "drawing": "Drawing",
    "block_counts": "Blocks counted",
    # takeoff.propose_shapes
    "document": "Document",
    "settings_target": "Applies to",
    "settings_request": "Your request",
    "settings_changes": "Changes",
    "profile": "Takeoff profile",
    "shape_count": "Shapes",
    "shape_total": "Total measured",
    "boq_position": "BOQ position",
    # takeoff.set_page_scale
    "scale": "Scale",
}

OPTIONS: dict[str, dict[str, str]] = {
    "settings_target": {
        "run": "This run only",
        "profile": "Takeoff profile",
        "company": "Company defaults",
    },
    "markup_category": {
        "overhead": "Overhead",
        "profit": "Profit",
        "tax": "Tax",
        "contingency": "Contingency",
        "insurance": "Insurance",
        "bond": "Bond",
        "other": "Other",
    },
    "markup_apply_to": {
        "direct_cost": "Direct cost",
        "cumulative": "Direct cost plus earlier markups",
    },
    "co_reason": {
        "client_request": "Requested by the client",
        "design_change": "Change in the design",
        "unforeseen": "Unforeseen site condition",
        "regulatory": "Required by a regulation or authority",
        "error": "Correction of an error or omission",
        "non_conformance": "Correction of a non-conformance",
        "value_engineering": "Value engineering proposal",
    },
    "quantity_kind": {
        "volume": "Volume",
        "area": "Area",
        "length": "Length",
        "count": "Count",
    },
    "relationship_type": {
        "FS": "Finish to start",
        "SS": "Start to start",
        "FF": "Finish to finish",
        "SF": "Start to finish",
    },
    "priority": {
        "low": "Low",
        "normal": "Normal",
        "high": "High",
        "urgent": "Urgent",
    },
    "task_type": {
        "task": "Task",
        "topic": "Topic",
        "information": "Information",
        "decision": "Decision",
        "personal": "Personal",
    },
    "yes_no": {
        "yes": "Yes",
        "no": "No",
    },
    # The RFI register's own scale: "critical" where tasks say "urgent".
    "rfi_priority": {
        "low": "Low",
        "normal": "Normal",
        "high": "High",
        "critical": "Critical",
    },
    "rfi_discipline": {
        "architectural": "Architectural",
        "structural": "Structural",
        "mep": "MEP",
        "electrical": "Electrical",
        "plumbing": "Plumbing",
        "civil": "Civil",
        "landscape": "Landscape",
    },
    # The risk register's own vocabularies (``risk.schemas``): the canonical five-level impact scale.
    "risk_category": {
        "technical": "Technical",
        "financial": "Financial",
        "schedule": "Schedule",
        "regulatory": "Regulatory",
        "environmental": "Environmental",
        "safety": "Safety",
        "procurement": "Procurement",
    },
    "risk_impact": {
        "very_low": "Very low",
        "low": "Low",
        "medium": "Medium",
        "high": "High",
        "critical": "Critical",
    },
    # The punch list's own scales: "medium" where tasks say "normal".
    "punch_priority": {
        "low": "Low",
        "medium": "Medium",
        "high": "High",
        "critical": "Critical",
    },
    "punch_category": {
        "structural": "Structural",
        "mechanical": "Mechanical",
        "electrical": "Electrical",
        "architectural": "Architectural",
        "fire_safety": "Fire safety",
        "plumbing": "Plumbing",
        "finishing": "Finishing",
        "hvac": "HVAC",
        "exterior": "Exterior",
        "landscaping": "Landscaping",
        "general": "General",
    },
}

NOTES: dict[str, str] = {
    "source_unit_differs": (
        "The cost database prices this per {{unit}}, the position is measured in {{line}}. Check the rate."
    ),
    "resources_no_fx": (
        "No exchange rate for {{currencies}} in this project, so those resources are left out of the unit rate. "
        "Add the rate in the project settings."
    ),
    "unpriced_lines": (
        "Some lines have no rate: the cost row is missing or its unit or currency does not fit. They are added "
        "with a zero rate for you to price."
    ),
    "scale_from_agent": (
        "The scale was read by the agent, not taken from a calibrated sheet. Check it against a known dimension."
    ),
    "scale_from_sheet": "The value uses the scale stored for this sheet.",
    "assembly_needs_prices": "No price found in your catalog or the installed cost databases for: {{names}}. Enter your price.",
    "assembly_no_region_factor": "No regional index is stored for {{region}}; prices are shown for their own region.",
    "settings_admin_only": "Only an administrator can confirm this change; it applies to everyone in the company.",
    "settings_change": "{{path}}: {{before}} -> {{after}}",
    "elements_without_quantity": "{{count}} matching elements carry no {{kind}} value and are not in the sum.",
    "co_number_assigned": "The change order number is assigned when it is created.",
    "markup_whole_bill": "No section was named, so the markup applies to the whole bill.",
    "shapes_uncalibrated": "This page has no calibrated scale, so the values stay empty until you calibrate it.",
    "scale_bare_ratio": "Read as 1:{{ratio}} without a unit. Check it against the scale printed on the sheet.",
    "scale_all_pages": "Applies to all {{count}} pages of the document.",
    "shapes_low_confidence": "{{count}} shapes have a confidence below 60 %. Check them on the page before you accept.",
    "link_recalculate": "Dates do not move until the schedule is recalculated.",
    "link_exists": "These activities are already linked ({{type}}, lag {{lag}} days); applying changes that link.",
    "assignee_unmatched": ('No project member matches "{{name}}", so the task will be created without an assignee.'),
    "assignee_ambiguous": (
        'Several project members match "{{name}}", so the task will be created without an assignee. '
        "Edit the assignee to pick one."
    ),
    # The same two cases for any other person field (an RFI's assignee, a risk owner, ...); the note
    # sits under the field it is about.
    "member_unmatched": 'No project member matches "{{name}}", so this field is left empty.',
    "member_ambiguous": 'Several project members match "{{name}}", so this field is left empty. Pick one from the list.',
    "linked_master": (
        "This line is the master of {{count}} linked lines. Changing its description, unit or rate "
        "changes those lines too."
    ),
    "linked_instance": (
        "This line is linked to a master line. Changing its description, unit or rate unlinks it, "
        "so it stops following the master."
    ),
    "top_level_position": "This bill has no sections, so the line is added at the top level.",
    "summary_activity": (
        "This is a summary activity. Its progress is normally worked out from the activities under it, "
        "so the next progress update of one of them replaces this value."
    ),
    "activity_started": "This activity has already started ({{progress}} % done). Check that moving its dates is intended.",
    "successors_not_moved": (
        "Only this activity moves. Activities linked to it keep their dates until the schedule is recalculated."
    ),
    "summary_dates": (
        "This is a summary activity. Its dates normally follow the activities under it, "
        "so the next recalculation may move it back."
    ),
}

REVERT_HINTS: dict[str, str] = {
    "measurement_linked": "Undo removes the measurement but any bill quantity already taken from it stays as it is.",
    "task_notifications": (
        "The assignee has already been notified. Undo deletes the task but cannot take that notification back."
    ),
    "position_unlinked": (
        "Applying this unlinked the line from its master. Undo restores the old values but does not link it again."
    ),
    # RFI numbers are the project's highest number plus one, so undoing the newest RFI hands its
    # number to the next one; the notification already sent names that number.
    "rfi_notifications": (
        "The assignee has already been notified. Undo deletes the RFI but cannot take that notification back, "
        "and the next RFI may be given the same number."
    ),
    "rfi_number": "Undo deletes the RFI, and the next RFI may be given the same number.",
    # Risk codes are the project's risk count plus one, so an undone code is handed out again.
    "risk_code": "Undo deletes the risk, and the next risk may be given the same code.",
    "risk_notifications": (
        "The risk owner has already been notified. Undo deletes the risk but cannot take that notification back, "
        "and the next risk may be given the same code."
    ),
    "risk_escalated": (
        "The risk was escalated as soon as it was logged, and the escalation notice has already gone out. "
        "Undo deletes the risk but cannot take that notice back."
    ),
    "schedule_link": "Undo removes the link, or restores the link type and lag it had before.",
    "schedule_dates": "Undo puts the old start and finish back. Linked activities moved in the meantime stay where they are.",
    "schedule_status": (
        "Undo restores the old progress, and the activity's status is worked out from it again, "
        "so the status it had before is not brought back."
    ),
}

ERRORS: dict[str, str] = {
    "rate_needs_source": (
        "That price is neither in the cost database nor in what you wrote. Pick a cost database item, or say the price."
    ),
    "cost_item_not_found": "The cost database item {{code}} was not found, or its code exists in several regions.",
    "rate_no_fx": "This rate is in {{currency}} and the project has no exchange rate to {{base}}. Add it first.",
    "no_resources": "There are no resources to add.",
    "sheet_not_found": "That sheet was not found in this project.",
    "scale_missing": (
        "This sheet has no scale yet, so a length or area cannot be measured. Calibrate the sheet first, "
        "or give the scale you read from it."
    ),
    "bad_geometry": "The points do not make a valid shape for this kind of measurement.",
    "assembly_unpriced": "Some components have no price yet. Enter your price for each before creating the assembly.",
    "settings_request_unclear": (
        "That request did not name a setting I can change. Try for example 'pavers: 8 in base depth, report in SF'."
    ),
    "action_disallowed_by_company": "Your company settings do not let the assistant propose this kind of change.",
    "pages_uncalibrated": "Calibrate the scale of the pages first, then run AI takeoff again.",
    "model_not_found": "That BIM model was not found in this project.",
    "no_elements": "No BIM element matches those filters.",
    "no_quantity": "The matching elements carry no value for that quantity.",
    "drawing_not_found": "That drawing was not found in this project.",
    "no_blocks": "No block matches those filters in the drawing.",
    "document_not_found": "That document was not found in this project.",
    "no_shapes": "Nothing measurable was found on that page.",
    "nothing_to_draw": "Nothing to draw: name features from the region, points on the drawing or a symbol.",
    "unknown_feature": "These features do not exist in the region: {{ids}}. Read the region again and use its ids.",
    "feature_kind_mismatch": "{{ids}} is the wrong kind of feature for this drawing tool.",
    "no_symbol_at_point": "There is no symbol at that point to count by example.",
    "points_off_drawing": "Most of those points are not on any line of the drawing, so they were not drawn.",
    "too_few_points": "Too few points for that shape.",
    "no_vector_layer": "This page has no vector drawing to snap to (a scan). Draw it by hand instead.",
    "scale_unclear": (
        'That is not a drawing scale. Write it like 1/8" = 1\'-0", 1" = 20\' or 1:100. For a known length, '
        "click its two ends with the Scale tool."
    ),
    "page_out_of_range": "That page does not exist in the document.",
    "draw_needs_scale": (
        "This page has no calibrated scale, so a length or area drawn on it would be a guess. Calibrate the page "
        "with the Scale tool, then accept again."
    ),
    "markup_not_found": "That markup no longer exists.",
    "order_not_found": "That change order no longer exists.",
    "order_not_draft": "Only a change order that is still a draft can be undone.",
    "lines_required": "Add at least one change line.",
    "validation_error": "Some values need fixing before this change can be applied.",
    "not_found": "This change is no longer available to you.",
    "project_required": "No project is selected. Open a project or name the project in your request.",
    "project_not_found": "The project was not found, or you do not have access to it.",
    "no_boq": "This project has no bill of quantities yet. Create one first.",
    "boq_not_found": "That bill of quantities was not found in this project.",
    "boq_ambiguous": "This project has several bills of quantities. Say which one to use.",
    "section_not_found": "That section was not found in the bill of quantities.",
    "section_ambiguous": "Several sections match. Say which one to use.",
    "position_not_found": "That position was not found.",
    "position_ambiguous": "Several positions match. Say which bill of quantities it is in.",
    "position_is_section": "That line is a section heading, not a priced position.",
    "no_change": "The proposed values are the same as the current ones, so there is nothing to change.",
    # Read by the person on the card and by the model at propose and undo time. Only an admin or a
    # manager may unlock a bill (``POST /boq/boqs/{id}/unlock/``), while anyone who can open the
    # bill may create a revision of it, so the text names both ways out.
    "locked": (
        "This bill of quantities is locked, so nothing was changed. Only an admin or a manager can unlock it. "
        "Ask one of them, or create a revision of the bill and make the change there."
    ),
    "target_changed": (
        "Someone changed this record after the assistant prepared the change, so nothing was applied. "
        "Ask the assistant again so it works from the current values."
    ),
    "changed_since_apply": (
        "This record was edited after the change was applied. Undoing it now would overwrite newer work, "
        "so open the record and adjust it by hand."
    ),
    "target_missing": "The record this change refers to no longer exists.",
    "not_pending": "This change has already been decided.",
    "not_editable": "This change can no longer be edited.",
    "not_applied": "Only an applied change can be undone.",
    "not_reversible": "This kind of change cannot be undone automatically.",
    "forbidden": "You do not have permission to make this change in this project.",
    "domain_error": "The change could not be saved.",
    "internal_error": "Something went wrong while saving the change.",
    "unknown_action": "This kind of change is not supported.",
    "module_unavailable": (
        "The part of the platform this change belongs to is switched off, so the change cannot be made now."
    ),
    "activity_not_found": "That schedule activity was not found in this project.",
    "link_other_schedule": "Both activities must be in the same schedule.",
    "link_self": "An activity cannot be linked to itself.",
    "link_type": "The link type must be FS, SS, FF or SF.",
    "link_cycle": "This link would close a loop in the schedule logic.",
    "activity_ambiguous": "Several schedule activities match. Say which one to use.",
    "activity_no_dates": "That activity has no start and finish dates yet, so it cannot be moved. Set its dates first.",
}

FIELD_ERRORS: dict[str, str] = {
    "required": "This field is required.",
    "not_a_number": "Enter a number.",
    "negative": "The value cannot be negative.",
    "too_long": "The text is too long.",
    "invalid_date": "Enter a date as YYYY-MM-DD.",
    "invalid_option": "Pick one of the listed options.",
    "not_editable": "This field cannot be edited.",
    "ordinal_taken": "This position number is already used in the bill.",
    "invalid_id": "This reference is not valid.",
    "not_whole_number": "Enter a whole number.",
    "percent_range": "Enter a percentage from 0 to 100.",
    "end_before_start": "The finish cannot be before the start.",
    "shift_required": "Say how many days to move it, or the new start date.",
    "shift_range": "Move it by at most five years.",
    "bad_geometry": "These points do not make a valid shape for this measurement.",
}

BLOCKED: dict[str, str] = {
    "permission": (
        "You do not have permission to make this change. Someone with the right role in this project can apply it."
    ),
    "module_unavailable": (
        "The part of the platform this change belongs to is switched off, so nobody can apply it until an "
        "administrator switches it on again."
    ),
}


def title_key(action_type: str) -> str:
    """i18n key of an action type's title, dots kept (``erp_chat.action.type.task.create``)."""
    return f"{TITLE_PREFIX}{action_type}"


def field_key(key: str) -> str:
    """i18n key of a field label."""
    return f"{FIELD_PREFIX}{key}"


def option_key(field: str, value: str) -> str:
    """i18n key of an enum option label."""
    return f"{OPTION_PREFIX}{field}.{value}"


def all_keys() -> dict[str, str]:
    """Every key an action can put on the wire, mapped to its English text."""
    keys: dict[str, str] = {}
    keys.update({title_key(k): v for k, v in TITLES.items()})
    keys.update({field_key(k): v for k, v in FIELDS.items()})
    for field, options in OPTIONS.items():
        keys.update({option_key(field, value): text for value, text in options.items()})
    keys.update({f"{NOTE_PREFIX}{k}": v for k, v in NOTES.items()})
    keys.update({f"{REVERT_HINT_PREFIX}{k}": v for k, v in REVERT_HINTS.items()})
    keys.update({f"{ERROR_PREFIX}{k}": v for k, v in ERRORS.items()})
    keys.update({f"{FIELD_ERROR_PREFIX}{k}": v for k, v in FIELD_ERRORS.items()})
    keys.update({f"{BLOCKED_PREFIX}{k}": v for k, v in BLOCKED.items()})
    return keys
