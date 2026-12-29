"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠IDOR (Insecure Direct Object Reference) anti-regression, v2.6.43+.

Pins the router-level ``verify_project_access`` calls in the single-resource
GET / PATCH / DELETE handlers across both sweeps:

v2.6.43 sweep:
    - ncr.router.{get,update,delete}_ncr
    - inspections.router.{get,update,delete}_inspection
    - meetings.router.{get,update,delete}_meeting
    - punchlist.router.{get,update,delete}_item
    - risk.router.{get,update,delete}_risk
    - takeoff.router.delete_document

v2.6.44 sweep:
    - rfi.router.{get,update,delete}_rfi
    - submittals.router.{get,update,delete}_submittal
    - correspondence.router.{get,update,delete}_correspondence
    - transmittals.router.{get,update,delete}_transmittal
    - markups.router.{get,update,delete}_markup
    - changeorders.router.{get,update,delete}_change_order

Approach: AST-inspect the handler bodies to verify each one calls
``verify_project_access`` and accepts ``session: SessionDep``. This catches
silent regressions where a refactor drops the IDOR guard without
necessarily breaking any existing test (because the routes still 200 for
the legit owner).

The actual cross-user 404 behaviour is exercised end-to-end by
``backend/tests/integration/test_idor_cross_user.py`` (added in the same
sweep). This file is the cheap static guard.

Route census
------------
``ROUTER_HANDLERS`` is hand maintained, which used to mean a router could
grow a handler without growing a guard and nothing would say so.
``test_object_scoped_routes_are_all_pinned`` closes that: it reads the route
decorators back out of the same ``router.py`` files and requires every route
whose path template names a specific record (``/{ncr_id}``,
``/{transmittal_id}/recipients/{recipient_id}``) to be either in
``ROUTER_HANDLERS`` or in ``_NOT_ROUTER_GATED`` with a written reason.

What it reads is decorator declarations in ``app/modules/<module>/router.py``,
which as of this sweep is where all sixteen audited modules declare all of
their routes: none of them holds a second ``APIRouter`` elsewhere in the
package, and none registers a route through ``add_api_route``. A module that
started doing either would be invisible here.

Two further things it deliberately does not cover, so nobody reads it as wider
than it is:

* Routes that take no path parameter. ``GET /?project_id=...`` and
  ``POST /`` need a project check just as much, but their scope comes from
  the query string or the body and cannot be read off the path, so no
  honest predicate over route shape catches them. Many are pinned anyway;
  they are just not *required* to be.
* Modules outside ``ROUTER_HANDLERS``. The census iterates the audited
  modules, so a brand-new module arrives with no coverage at all. Widening
  it to all of ``app/modules`` would go red immediately and is a separate
  piece of work.

Everything here stays on the AST on purpose: no import of ``create_app``, no
database, no network, which is what lets this file sit in a blocking lane and
finish in seconds.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROUTER_HANDLERS: dict[str, list[str]] = {
    # Vendors, catalog items, price lists and discounts are tenant master data with no
    # project (see _NOT_ROUTER_GATED). The item document routes reach Documents rows,
    # which are project scoped, so the router checks the document's project.
    "supplier_catalogs": [
        "list_item_attachments",
        "add_item_attachment",
        "delete_item_attachment",
    ],
    # Every route of the plant register is project scoped; the handlers reach the
    # project check through _plant_read, _plant_edit or _plant_manage, the site
    # plant ones call it directly.
    "plant_register": [
        "get_catalogue",
        "get_settings",
        "submittal_lead_time",
        "put_settings",
        "list_items",
        "create_item",
        "get_item",
        "update_item",
        "transition_item",
        "sync_item",
        "set_route",
        "handover_item",
        "list_quotes",
        "add_quote",
        "set_basis",
        "list_slots",
        "create_slot",
        "update_slot",
        "transition_slot",
        "list_papers",
        "create_paper",
        "update_paper",
        "submit_paper",
        "withdraw_paper",
        "list_limits",
        "put_limits",
        "limit_matrix",
        "list_spares",
        "create_spare",
        "update_spare",
        "transition_spare",
        "delete_spare",
        "list_it_services",
        "create_it_service",
        "update_it_service",
        "transition_it_service",
        "delete_it_service",
        "long_lead",
        "frame_summary",
        "readiness",
        "validation",
        "escalate",
        "export",
        "list_site_plant_positions",
        "place_site_plant_position",
        "get_site_plant_position",
        "move_site_plant_position",
        "remove_site_plant_position",
    ],
    # Every project route of the module; the framework routes are tenant scoped, see _NOT_ROUTER_GATED.
    "stakeholders": [
        "list_gates",
        "list_requirements",
        "list_release_items",
        "get_settings",
        "put_settings",
        "list_stakeholders",
        "create_stakeholder",
        "get_stakeholder",
        "update_stakeholder",
        "archive_stakeholder",
        "list_assessments",
        "create_assessment",
        "grid",
        "list_plan_items",
        "due",
        "create_plan_item",
        "update_plan_item",
        "delete_plan_item",
        "record_occurrence",
        "list_events",
        "create_event",
        "update_event",
        "delete_event",
        "list_commitments",
        "create_commitment",
        "get_commitment",
        "update_commitment",
        "transition_commitment",
        "sweep",
        "readiness",
        "validation",
        "export_register",
        "file_frame_document",
        "list_roles",
        "put_role_holders",
        "list_bodies",
        "create_body",
        "update_body",
        "delete_body",
        "put_members",
        "get_mandates",
        "put_mandates",
        "who_decides",
        "conflicts",
        "export_organisation",
    ],
    # Every project route of the module; the authority schedule routes are tenant scoped, see _NOT_ROUTER_GATED.
    "commitment_release": [
        "project_capabilities",
        "project_references",
        "transfer_targets",
        "get_matrix",
        "set_matrix",
        "list_assignments",
        "put_assignments",
        "generate_routes",
        "pin_tier_route",
        "unpin_tier_route",
        "list_items",
        "create_item",
        "get_item",
        "patch_item",
        "hold_item",
        "add_link",
        "remove_link",
        "add_precondition",
        "remove_precondition",
        "confirm_precondition",
        "preview_release",
        "request_release",
        "withdraw_release",
        "decide_release",
        "preview_abort",
        "request_abort",
        "transfer_item",
        "release_history",
        "get_abort_terms",
        "put_abort_terms",
        "exposure",
        "save_scenario",
        "list_scenarios",
        "check",
        "validation",
        "export_matrix",
    ],
    # Every project route of the module; each awaits _economics_svc, which checks project access first.
    "economics": [
        "export",
        "get_plan",
        "start_plan",
        "patch_plan",
        "get_business_case",
        "add_flow_line",
        "patch_flow_line",
        "delete_flow_line",
        "get_cost_frame",
        "add_frame_line",
        "patch_frame_line",
        "delete_frame_line",
        "generate_frame",
        "get_financing",
        "add_source",
        "patch_source",
        "delete_source",
        "add_tranche",
        "patch_tranche",
        "delete_tranche",
        "propose",
        "withdraw",
        "approve",
        "reopen",
        "close_reopening",
        "readiness",
        "validation",
        "get_registers",
        "add_security",
        "patch_security",
        "delete_security",
        "add_insurance",
        "patch_insurance",
        "delete_insurance",
        "put_tax",
        "put_process",
    ],
    # Every project route awaits _delivery_svc, which checks project access before it builds the service.
    "delivery_model": [
        "pinned_catalogue",
        "get_model",
        "set_model",
        "patch_model",
        "change_catalogue",
        "close_reopening",
        "reopen",
        "approve",
        "comparison",
        "list_options",
        "add_option",
        "update_option",
        "delete_option",
        "list_criteria",
        "patch_weights",
        "put_scores",
        "prefill_scores",
        "propose",
        "withdraw",
        "current_decision",
        "decision_history",
        "allocation_matrix",
        "put_allocation",
        "confirm_allocations",
        "seed_risks",
        "list_packages",
        "create_package",
        "derive_packages",
        "consistency",
        "update_package",
        "delete_package",
        "set_package_status",
        "link_package",
        "unlink_package",
        "list_ofi",
        "create_ofi",
        "update_ofi",
        "delete_ofi",
        "set_ofi_route",
        "set_ofi_status",
        "readiness",
        "validation",
        "export",
        "list_contract_items",
        "create_contract_item",
        "update_contract_item",
        "delete_contract_item",
    ],
    # Every project route of the module; the framework agreement routes are tenant scoped, see _NOT_ROUTER_GATED.
    "procurement_concept": [
        "pinned_catalogue",
        "rule_snapshots",
        "override_rule",
        "get_concept",
        "set_concept",
        "concept_action",
        "readiness",
        "findings",
        "list_packages",
        "list_gates",
        "list_advance_releases",
        "list_tender_packages",
        "list_cost_refs",
        "put_package",
        "package_state",
        "threshold_check",
        "consistency",
        "create_execution",
        "link_execution",
        "project_frameworks",
        "list_profiles",
        "create_profile",
        "update_profile",
        "delete_profile",
        "list_candidates",
        "add_candidate",
        "patch_candidate",
        "delete_candidate",
        "put_scores",
        "add_reference",
        "delete_reference",
        "confirm_shortlist",
        "list_soundings",
        "create_sounding",
        "patch_sounding",
        "delete_sounding",
        "schedule",
        "confirm_schedule",
        "validation",
        "export",
        "list_permit_conditions",
    ],
    "site_logistics": [
        # Gates, laydown zones and deliveries (each resolves the row's project first).
        "approve_delivery",
        "bill_coverage",
        "create_delivery",
        "create_gate",
        "create_zone",
        "delete_delivery",
        "delete_gate",
        "delete_zone",
        "get_delivery",
        "get_gate",
        "get_zone",
        "list_deliveries",
        "list_gates",
        "list_zones",
        "reject_delivery",
        "site_logistics_stats",
        "update_delivery",
        "update_gate",
        "update_zone",
        # Logistics plan (framework module 11), all under /projects/{project_id}/.
        "plan_add_document",
        "plan_balance",
        "plan_catalogue",
        "plan_create_area",
        "plan_create_complaint",
        "plan_create_coordination",
        "plan_create_customs",
        "plan_create_demand",
        "plan_create_line",
        "plan_create_media",
        "plan_create_permit",
        "plan_create_stage",
        "plan_create_transport",
        "plan_delete_area",
        "plan_delete_complaint",
        "plan_delete_coordination",
        "plan_delete_customs",
        "plan_delete_demand",
        "plan_delete_line",
        "plan_delete_media",
        "plan_delete_permit",
        "plan_delete_stage",
        "plan_delete_transport",
        "plan_export",
        "plan_frame_summary",
        "plan_get_concept",
        "plan_get_customs",
        "plan_get_neighbourhood",
        "plan_get_transport",
        "plan_list_areas",
        "plan_list_complaints",
        "plan_list_coordination",
        "plan_list_customs",
        "plan_list_demands",
        "plan_list_documents",
        "plan_list_lines",
        "plan_list_media",
        "plan_list_permits",
        "plan_list_stages",
        "plan_list_transports",
        "plan_pin_catalogue",
        "plan_put_allocations",
        "plan_put_concept",
        "plan_put_neighbourhood",
        "plan_readiness",
        "plan_sweep",
        "plan_validate",
        "board_can",
        "plan_link_options",
        "plan_sync_plant_demand",
        "plan_transition_complaint",
        "plan_transition_customs",
        "plan_transition_media",
        "plan_transition_permit",
        "plan_transition_stage",
        "plan_transition_transport",
        "plan_update_area",
        "plan_update_complaint",
        "plan_update_coordination",
        "plan_update_customs",
        "plan_update_demand",
        "plan_update_document",
        "plan_update_line",
        "plan_update_media",
        "plan_update_permit",
        "plan_update_stage",
        "plan_update_transport",
    ],
    "ncr": [
        "get_ncr",
        "update_ncr",
        "delete_ncr",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "close_ncr",
        "create_variation_from_ncr",
    ],
    "inspections": [
        "get_inspection",
        "merge_inspection",
        "inspection_merge_audit",
        "update_inspection",
        "delete_inspection",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "complete_inspection",
        "create_defect_from_inspection",
        "create_ncr_from_inspection",
        "inspection_merge_audit",
        "merge_inspection",
    ],
    "meetings": [
        "get_meeting",
        "update_meeting",
        "delete_meeting",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "add_meeting_action",
        "check_in_attendee",
        "complete_meeting",
        "delete_meeting_action",
        "distribute_meeting_minutes",
        "export_meeting_ics",
        "export_meeting_ics_alias",
        "export_meeting_pdf",
        "export_minutes_pdf",
        "generate_meeting_minutes",
        "get_meeting_minutes",
        "issue_meeting_minutes",
        "list_attendance",
        "list_meeting_actions",
        "list_minutes_revisions",
        "preview_minutes_issue",
        "revise_meeting_minutes",
        "materialize_meeting_series",
        "record_external_attendee",
        "series_action_register",
        "update_meeting_action",
        "update_meeting_minutes",
    ],
    "punchlist": [
        "get_item",
        "merge_item",
        "item_merge_audit",
        "update_item",
        "delete_item",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "pin_to_sheet",
        "remove_photo",
        "transition_status",
        "upload_photo",
        "item_merge_audit",
        "merge_item",
    ],
    "risk": [
        "get_risk",
        "update_risk",
        "delete_risk",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "escalate_project_risks",
        "risk_similar",
        "simulate_risks",
        "last_simulation",
        # Contingency position and drawdowns (18.4)
        "get_contingency_position",
        "confirm_contingency_drawdown",
        "reverse_contingency_drawdown",
    ],
    "takeoff": [
        "delete_document",
        # Audit B4, takeoff measurement IDOR sweep
        "list_measurements",
        "get_measurement",
        "update_measurement",
        "delete_measurement",
        "link_measurement_to_boq",
        "create_boq_position_from_measurement",
        # Drawing traceability of BOQ lines, gated through _boq_project_for
        "boq_drawing_refs",
        "set_position_drawing_ref",
        "measurement_summary",
        "export_measurements",
        "create_measurement",
        "bulk_create_measurements",
        # Audit B5, takeoff document IDOR sweep
        "upload_document",
        "get_document",
        "extract_tables",
        "download_document",
        "analyze_document",
        # Audit B6, CAD session IDOR sweep
        "cad_data_elements",
        "cad_data_aggregate",
        "cad_data_save",
        "cad_data_list_sessions",
        "cad_data_delete_session",
        "cad_group",
        "get_group_elements",
        "create_boq_from_cad_qto",
        "export_cad_group",
        "cad_data_describe",
        "cad_data_missingness",
        "cad_data_value_counts",
        "save_session_to_project",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "create_takeoff_from_source",
        "validate_document_scales",
        "quantity_notes",
        "detect_scale",
        "list_proposals",
        "plan_read_accept",
        "plan_read_get_run",
        "plan_read_proposals",
        "recognize_document",
        "review_measurement",
        "similar_symbols",
        "tag_counts",
        "update_document_page_scales",
    ],
    # v2.6.44 sweep
    "rfi": [
        "get_rfi",
        "update_rfi",
        "delete_rfi",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "close_rfi",
        "create_variation_from_rfi",
        "download_rfi_attachment",
        "export_rfi_pdf",
        "get_rfi_activity",
        "get_rfi_approval",
        "respond_to_rfi",
        "start_rfi_approval",
        "upload_rfi_attachment",
    ],
    "submittals": [
        "get_submittal",
        "update_submittal",
        "delete_submittal",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "add_submittal_attachment",
        "approve_submittal",
        "close_submittal",
        "download_submittal_attachment",
        "get_submittal_approval",
        "list_submittal_attachments",
        "remove_submittal_attachment",
        "review_submittal",
        "start_submittal_approval",
        "submit_submittal",
        "upload_submittal_attachment",
        "validate_submittal",
    ],
    "correspondence": [
        "get_correspondence",
        "update_correspondence",
        "delete_correspondence",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "download_attachment",
        "upload_attachment",
    ],
    "transmittals": [
        "get_transmittal",
        "update_transmittal",
        "delete_transmittal",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "acknowledge_receipt",
        "add_recipient",
        "issue_transmittal",
        "remove_recipient",
        "submit_response",
    ],
    "markups": [
        "get_markup",
        "update_markup",
        "delete_markup",
        # v2.6.48 sweep
        "link_to_boq",
        "get_summary",
        "export_markups",
        "update_stamp_template",
        "delete_stamp_template",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "create_markup_comment",
        "delete_markup_comment",
        "list_markup_comments",
    ],
    "changeorders": [
        "get_change_order",
        "update_change_order",
        "delete_change_order",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "add_item",
        "advance_approval",
        "approve_order",
        "clear_bond_premium",
        "delete_item",
        "execute_order",
        "get_approvals",
        "get_bond_premium",
        "preview_bond_premium",
        "publish_scenario",
        "record_external_approval",
        "reject_order",
        "save_actual_bond_premium",
        "save_bond_premium",
        "simulate_impact",
        "start_approval_chain",
        "submit_order",
        "update_item",
    ],
    # v2.6.47 sweep
    "requirements": [
        "export_project_eir_matrix",
        "get_set",
        "update_set",
        "delete_set",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "add_requirement",
        "attach_position",
        "bulk_add_requirements",
        "bulk_delete_requirements",
        "create_requirement_deliverable",
        # Reaches its project through the set named in the path. Was excused in
        # _NOT_ROUTER_GATED as a live gap until the guard was written.
        "create_set",
        "delete_requirement",
        "delete_requirement_deliverable",
        "detach_position",
        "export_requirements",
        "export_requirements_legacy",
        "get_project_eir_matrix",
        "get_requirement_deliverable_coverage",
        "import_from_text",
        "import_requirements_file",
        "link_requirement_to_bim",
        "link_to_position",
        "list_gates",
        "list_position_links",
        "list_requirement_deliverables",
        "requirement_similar",
        # Addressed by position rather than by set, so it resolves the project
        # through the bill the position sits in.
        "requirements_for_position",
        "run_gate",
        "update_requirement",
        "update_requirement_deliverable",
        "validate_set_against_bim_model",
    ],
    "documents": [
        "get_document",
        "download_document",
        "update_document",
        "delete_document",
        # Finding #25 - revision upload must funnel through the same
        # project-access gate as the other single-document handlers
        # (the folder-level write gate is pinned separately in
        # test_documents_revision_folder_write_gate.py).
        "upload_document_revision",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "create_document_share_link",
        "create_document_signed_link",
        "create_folder_share_link",
        "list_folder_share_links",
        "list_share_link_events",
        "revoke_share_link_by_id",
        "delete_bim_link",
        "delete_photo",
        "delete_sheet",
        "documents_similar",
        "get_document_references",
        "get_photo",
        "get_sheet",
        "get_sheet_thumbnail",
        "confirm_sheet_extraction",
        "get_sheet_versions",
        "get_revision_chain",
        "make_current_revision",
        "get_linked_records",
        "list_document_activity",
        "list_document_share_links",
        "revoke_document_share_link",
        "serve_photo_file",
        "serve_photo_thumbnail",
        "update_photo",
        "update_sheet",
    ],
    "teams": ["update_team", "delete_team"],
    # Round-6 audit, dwg_takeoff IDOR sweep. Every endpoint must funnel
    # through ``_gate_by_drawing`` / ``_gate_by_annotation`` /
    # ``_gate_by_group`` (or call ``verify_project_access`` directly for
    # the list-by-project_id endpoints).
    "dwg_takeoff": [
        "upload_drawing",
        "list_drawings",
        "get_drawing",
        "retry_drawing_conversion",
        "delete_drawing",
        "get_entities",
        "get_thumbnail",
        "update_drawing_scale",
        "update_layer_visibility",
        "create_annotation",
        "list_annotations",
        "update_annotation",
        "delete_annotation",
        "link_to_boq",
        "get_pins",
        "create_entity_group",
        "list_entity_groups",
        "delete_entity_group",
        "link_entity_group_to_boq",
        # Route census (test_object_scoped_routes_are_all_pinned)
        "compare_drawing_versions",
        "create_variation_from_drawing_diff",
        "download_drawing",
        "list_drawing_versions",
        "upload_drawing_revision",
    ],
    # Post-calculation reads and the quantity check. The quantity-check routes
    # take a bill id from the query or body, so the handler also refuses a bill
    # of another project (pinned in tests/modules/postcalc/test_quantity_check.py).
    "postcalc": [
        "get_productivity",
        "get_norm_outturn",
        "get_quantity_check",
        "set_quantity_baseline",
    ],
    # Tendering joined the census with the bidder price-entry links. Every
    # package route funnels through _verify_package_owner (loads the package,
    # then verify_project_access on its project), bids through
    # _verify_bid_access, and the addenda routes call verify_project_access on
    # the resolved package. The three public /bid-portal/{token}/ routes are
    # excluded in _NOT_ROUTER_GATED below.
    "central_purchasing": [
        "get_bundle",
        "update_bundle",
        "delete_bundle",
        "preview",
        "add_project",
        "update_project",
        "remove_project",
        "add_line",
        "update_line",
        "delete_line",
        "publish",
        "award",
        "call_off",
        "catalogues",
        "my_shares",
        "cost_lines",
    ],
    "tendering": [
        "get_package",
        "get_price_mirror",
        "get_procurement_plan",
        "validate_procurement_plan",
        "file_award_documents",
        "get_package_header",
        "preview_rejections",
        "put_package_header",
        "send_rejections",
        "validate_package_award",
        "get_package_bill_source",
        "export_package_gaeb_x86",
        "list_package_bid_files",
        "download_package_bid_file",
        "list_package_documents",
        "attach_package_documents",
        "detach_package_document",
        "set_submission_mode",
        "get_sealed_status",
        "open_sealed_bids",
        "validate_sealed_package",
        "check_bid_integrity",
        "get_package_scope",
        "change_package_scope",
        "discard_package_addendum",
        "update_package",
        "create_bid",
        "preview_x84_bid",
        "import_x84_bid",
        "list_bids",
        "update_bid",
        "compare_bids",
        "export_bid_comparison_xlsx",
        "export_bill_for_bidders_xlsx",
        "export_package_gaeb_x83",
        "apply_tender_winner",
        "list_package_recipients",
        "add_package_recipient",
        "preview_recipient_import",
        "import_package_recipients",
        "remove_package_recipient",
        "distribute_package",
        "list_bid_invitations",
        "create_bid_link",
        "revoke_bid_invitation",
        "get_package_preview",
        "delete_package",
        "cancel_package",
        "put_buyer_prices",
        "create_link_for_bid",
        "list_package_addenda",
        "create_package_addendum",
        "publish_package_addendum",
        "acknowledge_package_addendum",
        "get_leveling_matrix",
        "level_package_bids",
        "get_award_record",
        "record_award_record_note",
        "export_award_record_pdf",
        "export_tender_pdf",
        "export_award_letter_pdf",
        "export_award_letter_pdf_with_text",
        "export_rejection_letter_pdf",
        "export_rejection_letter_pdf_with_text",
        "link_invitation_party",
        "unlink_invitation_party",
        "link_bid_party",
        "unlink_bid_party",
        "validate_package_parties",
    ],
    "design_management": [
        # Sheets and completeness: every service call is scoped by project_id (_get filters on it, 404 otherwise).
        "completeness_gate",
        "completeness_overview",
        "release_completeness",
        "sheets_add",
        "sheets_delete",
        "sheets_generate",
        "sheets_import",
        "sheets_list",
        "sheets_patch",
        "get_setup",
        "put_setup",
        "patch_setup",
        "change_scheme",
        "report_hints",
        "wbs_tree",
        "wbs_create",
        "wbs_patch",
        "wbs_renumber_preview",
        "wbs_close",
        "wbs_delete",
        "wbs_unresolved",
        "roles_list",
        "roles_create",
        "roles_patch",
        "roles_delete",
        "ap_list",
        "ap_create",
        "ap_patch",
        "ap_submit",
        "ap_reopen",
        "reference_options",
        "dl_list",
        "dl_create",
        "dl_patch",
        "dl_delete",
        "num_preview",
        "num_allocate",
        "num_validate",
        "num_bulk",
        "num_renumber_preview",
        "num_renumber_apply",
        "drawings_list",
        "drawings_create",
        "drawings_patch",
        "drawings_supersede",
        "drawings_title_block",
        "dist_list",
        "dist_create",
        "dist_patch",
        "dist_delete",
        "rel_list",
        "rel_create",
        "rel_patch",
        "rel_preview",
        "rel_transition",
        "rel_issue",
        "rev_list",
        "rev_create",
        "rev_transition",
        "rev_conclude",
        "rev_comments",
        "rev_comment_add",
        "comment_move",
        "rpt_list",
        "rpt_create",
        "rpt_patch",
        "rpt_transition",
        "rpt_sync",
        "permit_list",
        "permit_create",
        "permit_get",
        "permit_patch",
        "permit_item_add",
        "permit_item_remove",
        "permit_transition",
        "permit_sync",
        "permit_conditions",
        "permit_condition_decide",
        "readiness",
        "validation",
        "export",
        "frame_document",
    ],
    # Project handbook: every route is project-scoped and awaits verify_project_access itself.
    "project_handbook": [
        "get_handbook",
        "create_handbook",
        "patch_handbook",
        "sync_chapters",
        "get_chapter",
        "patch_chapter",
        "submit_chapter",
        "approve_chapter",
        "return_chapter",
        "chapter_versions",
        "handbook_findings",
        "validation",
        "export",
        "get_data_room",
        "materialise_data_room",
        "place_document",
    ],
    # Engineering brief: every route is project-scoped and awaits verify_project_access itself.
    "engineering_brief": [
        "pinned_catalogue",
        "get_brief",
        "set_brief",
        "patch_brief",
        "submit_brief",
        "approve_brief",
        "return_brief",
        "brief_findings",
        "list_requirements",
        "create_requirement",
        "update_requirement",
        "delete_requirement",
        "list_concepts",
        "create_concept",
        "concepts_from_catalogue",
        "update_concept",
        "set_concept_status",
        "delete_concept",
        "list_programme",
        "create_programme",
        "update_programme",
        "delete_programme",
        "list_milestones",
        "create_milestone",
        "milestones_from_catalogue",
        "milestones_from_gates",
        "backplan",
        "publish_schedule",
        "update_milestone",
        "delete_milestone",
        "readiness",
        "validation",
        "export",
        "list_gates",
        "list_studies",
        "create_study",
        "update_study",
        "delete_study",
        "list_specification_issues",
        "issue_specification",
    ],
    # Staffing: every route is project-scoped and awaits verify_project_access
    # itself; personnel-file routes add rule 13 (tier plus relationship) in the
    # service. Route census (test_object_scoped_routes_are_all_pinned).
    "staffing": [
        "pinned_catalogue",
        "get_plan",
        "set_plan",
        "patch_plan",
        "change_catalogue",
        "preview_catalogue_change",
        "submit_plan",
        "approve_plan",
        "return_plan",
        "plan_findings",
        "list_positions",
        "create_position",
        "positions_from_catalogue",
        "update_position",
        "set_position_status",
        "delete_position",
        "request_resource",
        "create_fill",
        "confirm_fill",
        "end_fill",
        "delete_fill",
        "list_handovers",
        "create_handover",
        "update_handover",
        "delete_handover",
        "org_chart",
        "compliance",
        "planned_vs_actual",
        "readiness",
        "validation",
        "export",
        "list_files",
        "create_file",
        "get_file",
        "file_access_log",
        "export_own_file",
        "update_file",
        "end_file",
        "hold_file",
        "release_file",
        "erase_file",
        "record_document",
        "verify_document",
        "waive_document",
        "create_travel",
        "update_travel",
        "set_travel_status",
        "delete_travel",
        "create_leave",
        "update_leave",
        "set_leave_status",
        "delete_leave",
        "upcoming",
    ],
    # Every project-scoped route; the tenant catalogue routes are excused below.
    "project_governance": [
        "get_model",
        "set_model",
        "change_model",
        "update_model_settings",
        "list_areas",
        "update_area",
        "list_gates",
        "get_gate",
        "prepare_gate",
        "submit_gate",
        "decide_gate",
        "reopen_gate",
        "resume_gate",
        "plan_gate",
        "list_gate_decisions",
        "confirm_check",
        "tick_criterion",
        "check_not_applicable",
        "add_condition",
        "list_documents",
        "create_document",
        "attach_document",
        "submit_document",
        "return_document",
        "document_history",
        "create_change_request",
        "list_change_requests",
        "list_conditions",
        "clear_condition",
        "waive_condition",
        "escalate_conditions",
        "validate_project",
        "export_trail",
        "get_matrix",
    ],
    # Every project-scoped route; the tenant catalogue routes are excused below.
    "permits": [
        "get_roadmap",
        "put_roadmap",
        "propose",
        "accept",
        "list_requirements",
        "create_requirement",
        "patch_requirement",
        "delete_requirement",
        "put_dependencies",
        "push_milestone",
        "timeline",
        "list_applications",
        "create_application",
        "get_application",
        "patch_application",
        "transition_application",
        "add_clock_event",
        "deemed",
        "record_decision",
        "complete_register",
        "correct_decision",
        "list_permits",
        "start_notice",
        "interruption_notice",
        "resumption_notice",
        "transition_permit",
        "create_condition",
        "propose_conditions",
        "extract_conditions",
        "list_conditions",
        "get_condition",
        "patch_condition",
        "assign_owner",
        "add_evidence",
        "remove_evidence",
        "submit_evidence",
        "discharge",
        "breach",
        "in_compliance",
        "confirm_proposal",
        "condition_requirement",
        "escalate",
        "readiness",
        "validation",
        "export",
        "publish_frame_document",
    ],
    # Every route: each one is project scoped and builds its service through ``_project_service``.
    "quality_concept": [
        "get_concept",
        "create_concept",
        "patch_concept",
        "apply_documentation_set",
        "pin_catalogue",
        "list_catalogues",
        "list_options",
        "get_catalogue",
        "submit_concept",
        "approve_concept",
        "reopen_concept",
        "concept_action",
        "revisions",
        "list_standards",
        "create_standard",
        "patch_standard",
        "delete_standard",
        "list_requirements",
        "add_requirement",
        "list_certifications",
        "create_certification",
        "patch_certification",
        "transition_certification",
        "delete_certification",
        "add_credits",
        "patch_credit",
        "delete_credit",
        "list_proofs",
        "create_proof",
        "patch_proof",
        "delete_proof",
        "generate_proofs",
        "coverage",
        "request_waiver",
        "decide_waiver",
        "proof_action",
        "list_links",
        "add_link",
        "remove_link",
        "link_candidates",
        "list_stages",
        "apply_stages",
        "add_stage",
        "patch_stage",
        "delete_stage",
        "stage_matrix",
        "sync_progress",
        "open_test",
        "record_result",
        "request_release",
        "stage_na",
        "stage_reinstate",
        "stage_depends",
        "list_units",
        "create_unit",
        "patch_unit",
        "delete_unit",
        "request_unit",
        "unit_dates",
        "refuse_unit",
        "confirm_effect",
        "unit_action",
        "list_surveys",
        "create_survey",
        "patch_survey",
        "survey_action",
        "pair_survey",
        "delete_survey",
        "list_expert_reports",
        "create_expert_report",
        "patch_expert_report",
        "delete_expert_report",
        "readiness",
        "validation",
        "export",
        "list_permit_conditions",
    ],
    # The menu badge counts: with ?project_id= the handler checks that project
    # first; without it the counts cover accessible_project_ids only.
    "dashboard": ["get_nav_badges"],
    # Leases are project scoped; every handler checks the lease's (or the query's) project.
    "leasing": [
        "list_leases",
        "create_lease",
        "rent_roll",
        "arrears",
        "export_leases",
        "run_schedule",
        "get_lease",
        "update_lease",
        "delete_lease",
        "activate_lease",
        "terminate_lease",
        "renew_lease",
        "review_lease",
        "get_schedule",
        "regenerate_schedule",
        "validate_lease",
        "link_document",
        "unlink_document",
    ],
    # Associations, keys, budgets and lines are project scoped; every handler checks the owning project.
    "service_charges": [
        "list_associations",
        "create_association",
        "run_demands",
        "get_key",
        "update_key",
        "delete_key",
        "get_budget",
        "update_budget",
        "delete_budget",
        "approve_budget",
        "budget_units",
        "add_budget_line",
        "update_budget_line",
        "delete_budget_line",
        "list_demands",
        "get_reconciliation",
        "compute_reconciliation",
        "post_reconciliation",
        "get_association",
        "update_association",
        "delete_association",
        "list_keys",
        "create_key",
        "list_budgets",
        "create_budget",
        "validate_association",
        "export_association",
    ],
}


def _load_module_ast(module: str) -> ast.Module:
    """Read the module's router.py and parse to AST."""
    here = Path(__file__).resolve()
    repo = here.parents[2]  # tests/unit/<file> -> backend/
    router = repo / "app" / "modules" / module / "router.py"
    return ast.parse(router.read_text(encoding="utf-8"), filename=str(router))


def _find_handler(tree: ast.Module, name: str) -> ast.AsyncFunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return node
    return None


def _arg_names(fn: ast.AsyncFunctionDef) -> list[str]:
    return [a.arg for a in fn.args.args]


# Wrappers that themselves call verify_project_access. Adding a name here
# is a deliberate audit decision: the wrapper must do an equivalent or
# stricter project-scope check before the handler mutates state.
_GUARD_WRAPPERS = frozenset(
    {
        "verify_project_access",
        "_authorize_stamp_mutation",
        # documents.router replaced raw verify_project_access with a strict
        # superset that *also* checks folder ACLs (v2.9.42 refactor).
        "_verify_project_membership_or_404",
        # documents.router: project membership plus folder read (and folder
        # write for mutations) in one helper, used by the revision routes.
        "_readable_document",
        # Audit B5, takeoff document access helper (gates by owning project
        # or owner-user for standalone uploads).
        "_verify_takeoff_doc_access",
        # Audit B6, CAD extraction session access helper.
        "_verify_cad_session_access",
        # Round-6 audit, dwg_takeoff IDOR sweep. Each helper resolves the
        # resource's owning project_id and delegates to verify_project_access.
        "_gate_by_drawing",
        # plant_register.router: each calls verify_project_access first, then
        # checks the right the write needs. Module-unique names on purpose: other
        # routers have a plain ``_read`` or ``_edit`` that checks nothing.
        "_plant_read",
        "_plant_edit",
        "_plant_manage",
        # delivery_model.router: checks project access, then returns the service.
        "_delivery_svc",
        "_gate_by_annotation",
        "_gate_by_group",
        # teams.router, resolves the team's owning project and delegates to
        # verify_project_access, normalising its 404 to "Team not found" so a
        # team id cannot be probed for existence across projects.
        "_gate_team_admin",
        # requirements.router, shared export path for both the ``?format=``
        # and the ``export.{ext}`` flavours. It resolves the set's owning
        # project and calls verify_project_access before reading any row.
        "_export_dispatch",
        # central_purchasing.router: a bundle is opened only by its creator, an admin or someone who may
        # open one of its projects (verify_project_access per project); anyone else gets 404.
        "_open_bundle_or_404",
        # tendering.router: _verify_package_owner loads the package and calls
        # verify_project_access on its project; _verify_bid_access loads the
        # bid and delegates to _verify_package_owner for its package.
        "_verify_package_owner",
        "_verify_bid_access",
        # tendering.router: awaits verify_project_access on the project in the query; the procurement
        # plan service then 404s a bill that is not part of that project, so a bill id alone reads nothing.
        "_verify_tender_project_owner",
        # permits.router: the one place a handler gets its PermitService. It awaits
        # verify_project_access(project_id, user_id, session) before it returns the
        # service, so a handler cannot read or write a row of a project it has not
        # been checked against. Named for the module on purpose: a bare ``_svc``
        # exists in other routers and does not check anything there.
        "_permits_service",
        # quality_concept.router: _project_service calls verify_project_access on the path's project
        # before it builds the service every handler works through.
        "_project_service",
        # economics.router: the one place a handler gets its EconomicsService. It awaits
        # verify_project_access(project_id, user_id, session) before it returns the service.
        "_economics_svc",
        # takeoff.router: _boq_project_for loads the bill and awaits verify_project_access on its
        # project before the drawing-ref handlers read or write a position.
        "_boq_project_for",
        # documents.router: loads the share link and awaits verify_project_access on its project
        # (404 when the link is unknown or has no project) before the handler touches it.
        "_owned_link",
    }
)


# Handlers that don't use the canonical `session` arg name. Each entry
# maps "module.handler" -> the actual session-parameter name. Most
# routers use `session: SessionDep` but some (notably takeoff's CAD
# subsystem) use `db_session` to disambiguate from CAD-session objects.
_SESSION_ARG_OVERRIDES: dict[str, str] = {
    "takeoff.cad_data_elements": "db_session",
    "takeoff.cad_data_aggregate": "db_session",
    "takeoff.cad_data_save": "db_session",
    "takeoff.cad_data_list_sessions": "db_session",
    "takeoff.cad_data_delete_session": "db_session",
    "takeoff.cad_group": "db_session",
    "takeoff.get_group_elements": "db_session",
    "takeoff.create_boq_from_cad_qto": "db_session",
    "takeoff.export_cad_group": "db_session",
    "takeoff.cad_data_describe": "db_session",
    "takeoff.cad_data_missingness": "db_session",
    "takeoff.cad_data_value_counts": "db_session",
    "takeoff.save_session_to_project": "db_session",
}


def _calls_verify_project_access(fn: ast.AsyncFunctionDef) -> bool:
    """True if any await expression in the body calls a recognised guard."""
    for node in ast.walk(fn):
        if isinstance(node, ast.Await):
            inner = node.value
            if isinstance(inner, ast.Call):
                func = inner.func
                if isinstance(func, ast.Name) and func.id in _GUARD_WRAPPERS:
                    return True
                if isinstance(func, ast.Attribute) and func.attr in _GUARD_WRAPPERS:
                    return True
    return False


@pytest.mark.parametrize(("module", "handler"), [(m, h) for m, hs in ROUTER_HANDLERS.items() for h in hs])
def test_handler_calls_verify_project_access(module: str, handler: str) -> None:
    """Each handler must `await verify_project_access(...)` somewhere in its body.

    Why: dropping this call silently re-opens IDOR (the route would still
    200 for legit owners, so e2e suites that only test the happy path
    wouldn't catch the regression).
    """
    tree = _load_module_ast(module)
    fn = _find_handler(tree, handler)
    assert fn is not None, f"handler {module}.router.{handler} not found"
    assert _calls_verify_project_access(fn), (
        f"{module}.router.{handler} does not call verify_project_access, IDOR guard regression"
    )


@pytest.mark.parametrize(("module", "handler"), [(m, h) for m, hs in ROUTER_HANDLERS.items() for h in hs])
def test_handler_takes_session_dep(module: str, handler: str) -> None:
    """Each handler must accept a session-style param so the IDOR helper
    can do its DB lookup. Catches refactors that drop the param along
    with the verify call.

    Most modules use ``session: SessionDep``; takeoff's CAD-data
    endpoints rename it to ``db_session`` to disambiguate from the
    CAD-extraction "session" concept, those are listed in
    ``_SESSION_ARG_OVERRIDES``.
    """
    tree = _load_module_ast(module)
    fn = _find_handler(tree, handler)
    assert fn is not None
    args = _arg_names(fn)
    expected = _SESSION_ARG_OVERRIDES.get(f"{module}.{handler}", "session")
    assert expected in args, (
        f"{module}.router.{handler} no longer takes a `{expected}` arg, verify_project_access cannot run"
    )


# ── Route census: keeps ROUTER_HANDLERS from going stale ─────────────────────
#
# Everything above is hand maintained, and a hand-maintained list in a lane
# that blocks merges is worth exactly as much as the memory of whoever last
# edited the router. The census reads the real route decorators back out of
# the same router modules and fails when an object-scoped route is in neither
# ROUTER_HANDLERS nor the named exclusions, so a new handler cannot join the
# codebase without joining the guard or being argued about in writing.

_HTTP_METHOD_DECORATORS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})

# Stand-in for a route path this file cannot read statically, e.g.
# ``@router.get(SOME_CONSTANT)``. Every audited router spells its paths as
# literals today, and this exists so that stops being an assumption: a path
# the census cannot parse counts as object-scoped, so the route argues its way
# out through _NOT_ROUTER_GATED rather than disappearing from the count.
_UNREADABLE_PATH = "<path is not a string literal>"


def _decorated_routes(tree: ast.Module) -> dict[str, set[str]]:
    """Map handler name -> the ``METHOD /path`` templates it is registered under.

    One function can carry several route decorators (a few modules register
    the trailing-slash and no-slash spellings on the same handler) so the
    paths are a set rather than a single value.
    """
    routes: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if not isinstance(func, ast.Attribute) or func.attr not in _HTTP_METHOD_DECORATORS:
                continue
            if decorator.args and isinstance(decorator.args[0], ast.Constant):
                path = str(decorator.args[0].value)
            else:
                path = _UNREADABLE_PATH
            routes.setdefault(node.name, set()).add(f"{func.attr.upper()} {path}")
    return routes


def _is_object_scoped(paths: set[str]) -> bool:
    """True when a route template names one specific record in the URL.

    ``/{ncr_id}``, ``/{meeting_id}/minutes/`` and
    ``/{transmittal_id}/recipients/{recipient_id}`` all address a single row
    the caller has to be allowed to reach, which is the shape IDOR takes. A
    template with no parameter (``GET /``, ``POST /``, ``/export/``) picks its
    scope out of the query string or the body instead, and this file does not
    claim to cover those, see the docstring for what that leaves uncovered.

    A path the census could not read is treated as object-scoped: guessing
    "probably fine" about a route nobody can see is how a gap gets in.
    """
    return any("{" in path or path.endswith(_UNREADABLE_PATH) for path in paths)


# Object-scoped routes deliberately left out of ROUTER_HANDLERS, each with the
# reason it is out. The reasons are written per route on purpose: a computed
# exclusion ("everything under /converters/", "everything the guard scan reads
# as unguarded") would quietly absorb the next route added beside it, which is
# the exact regression this census exists to catch. Removing a route from the
# codebase means removing its line here, test_exclusions_name_a_live_route
# fails on a stale entry rather than letting it shadow a future handler.
_NOT_ROUTER_GATED: dict[str, str] = {
    # Inbox rows belong to a user, not a project: InboxActionService resolves the
    # id inside the caller's own inbox and answers 404 for anybody else's.
    "dashboard.acknowledge_inbox_item": "User-owned inbox row, resolved in the caller's own inbox; others 404.",
    "dashboard.dismiss_inbox_item": "User-owned inbox row, resolved in the caller's own inbox; others 404.",
    "dashboard.restore_inbox_item": "User-owned inbox row, resolved in the caller's own inbox; others 404.",
    # supplier_catalogs: master data has no project; project records are checked in the service.
    "supplier_catalogs.get_vendor": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.update_vendor": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.delete_vendor": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.suspend_vendor": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.blacklist_vendor": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.rate_vendor": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.list_vendor_kyc": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.add_vendor_kyc": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.recompute_vendor_scorecard": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.list_vendor_scorecards": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.vendor key.",
    "supplier_catalogs.update_catalog_item": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.delete_catalog_item": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.price_comparison": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.create_price_list": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.import_price_list": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.preview_price_list_import": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.commit_price_list_import": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.list_vendor_price_lists": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.list_price_list_entries": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.validate_price_list": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.catalog key.",
    "supplier_catalogs.list_vendor_discounts": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.discount key.",
    "supplier_catalogs.create_vendor_discount": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.discount key.",
    "supplier_catalogs.update_vendor_discount": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.discount key.",
    "supplier_catalogs.delete_vendor_discount": "names supplier master data (vendor, catalog item, price list or discount agreement), which has no owning project; gated by RequirePermission on the supplier_catalogs.discount key.",
    "supplier_catalogs.update_tolerance_profile": "names a tenant 3-way-match tolerance profile, not a project record; gated by supplier_catalogs.vendor.admin.",
    "supplier_catalogs.delete_tolerance_profile": "names a tenant 3-way-match tolerance profile, not a project record; gated by supplier_catalogs.vendor.admin.",
    "supplier_catalogs.submit_pr": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.approve_pr": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.reject_pr": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.convert_pr_to_po": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.send_po": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.acknowledge_po": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.close_po": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.match_invoice": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.update_warehouse": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.delete_warehouse": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.list_warehouse_balances": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "supplier_catalogs.stocktake": "Addresses a project record whose project the service resolves from the row and checks with SupplierCatalogsService._guard_project (verify_project_access) before acting.",
    "commitment_release.get_schedule": "catalogue_id names a tenant authority schedule, not a project record; the service resolves it under the caller's tenant",
    "commitment_release.update_schedule": "catalogue_id names a tenant authority schedule, not a project record; the service resolves it under the caller's tenant",
    "commitment_release.publish_schedule": "catalogue_id names a tenant authority schedule, not a project record; the service resolves it under the caller's tenant",
    "commitment_release.diff_schedule": "catalogue_id names a tenant authority schedule, not a project record; the service resolves it under the caller's tenant",
    "procurement_concept.get_framework": "framework_id names a tenant framework agreement, not a project record; the service resolves it under the caller's tenant",
    "procurement_concept.patch_framework": "framework_id names a tenant framework agreement, not a project record; the service resolves it under the caller's tenant",
    "procurement_concept.framework_state": "framework_id names a tenant framework agreement, not a project record; the service resolves it under the caller's tenant",
    "procurement_concept.framework_ledger": "framework_id names a tenant framework agreement, not a project record; the service resolves it under the caller's tenant",
    "procurement_concept.profile_values": "code names a jurisdiction profile shipped with the platform, not a project record; confirmations are read under the caller's tenant",
    "procurement_concept.confirm_profile_value": "code names a jurisdiction profile shipped with the platform, not a project record; the confirmation is written under the caller's tenant",
    "procurement_concept.revoke_profile_value": "confirmation_id names a tenant confirmation, not a project record; the delete filters on the caller's tenant",
    "stakeholders.get_shipped_framework": (
        "framework_id names a framework shipped with the product (a file in the package), the same for "
        "every tenant, so there is no owning project to check."
    ),
    "stakeholders.get_framework": (
        "catalogue_id names a tenant framework in module 1's catalogue store, not a project row. "
        "CatalogueStore.get resolves it under the caller's tenant and answers 404 for any other tenant's."
    ),
    "stakeholders.update_framework": (
        "catalogue_id names a tenant framework in module 1's catalogue store, not a project row. "
        "CatalogueStore.get resolves it under the caller's tenant and answers 404 for any other tenant's."
    ),
    "stakeholders.publish_framework": (
        "catalogue_id names a tenant framework in module 1's catalogue store, not a project row. "
        "CatalogueStore.get resolves it under the caller's tenant and answers 404 for any other tenant's."
    ),
    "stakeholders.diff_framework": (
        "catalogue_id names a tenant framework in module 1's catalogue store, not a project row. "
        "CatalogueStore.get resolves it under the caller's tenant and answers 404 for any other tenant's."
    ),
    "meetings.materialize_meeting_series_no_slash": (
        "Underscore mirror of POST /series/{master_id}/materialize/. It awaits "
        "materialize_meeting_series, which is pinned above, so the guard runs once in the delegate."
    ),
    # takeoff's /converters/ subtree administers converter binaries on the
    # host. The ids there name software from a fixed table, not tenant rows,
    # so there is no owning project for verify_project_access to resolve.
    "takeoff.verify_converter": (
        "converter_id names an entry in the host's fixed _CONVERTER_META table, not a tenant row, "
        "so there is no owning project to check. It is gated by RequirePermission('takeoff.read'), "
        "because answering it spawns the converter binary."
    ),
    "takeoff.get_install_progress": (
        "Reports install progress for a host converter binary. Same fixed converter table, no owning project. "
        "Open to an anonymous caller by design, with the fields naming the host's own disk emptied for one, "
        "see test_an_anonymous_caller_is_not_told_where_the_server_keeps_its_files.py."
    ),
    "takeoff.install_converter": (
        "Installs a converter binary on the host, gated by RequirePermission('takeoff.create'). "
        "The id names software, not a tenant row."
    ),
    "takeoff.install_from_manifest": (
        "Installs a named component from the host manifest. component_name is a build artifact name, not an object id."
    ),
    "takeoff.uninstall_converter": (
        "Removes a converter binary from the host. Same fixed converter table, no owning project."
    ),
    "markups.delete_scale": (
        "Scale configs hang off a document and documents carry no project FK yet, so there is no "
        "project to verify. The handler reads created_by inline and answers 403 to anyone else."
    ),
    "documents.get_share_link_info": (
        "Public by design, the share token is itself the capability. Answers before any password "
        "is entered so the share page can show a filename; revoked links 404 like unknown ones."
    ),
    "documents.access_share_link_endpoint": (
        "Public by design, redeems the share token and checks the link password. Demanding "
        "project membership here would defeat the point of an external share link."
    ),
    "documents.serve_share_link_file": ("Public by design, serves the bytes behind a redeemed share token."),
    "documents.list_folder_share": (
        "Public by design, the folder share token is the capability. open_link checks the password, "
        "expiry and revocation, and the listing is limited to the shared folder's subtree."
    ),
    "documents.serve_folder_share_file": (
        "Public by design, serves one file behind a redeemed folder share token; folder_document "
        "answers 404 for anything outside the shared subtree."
    ),
    # teams.router gates one layer down instead. Every handler below hands
    # actor_id= to TeamService, which funnels through get_team_in_project /
    # _assert_team_access and answers 404 for a team in a project the caller
    # cannot reach. This file pins router-level guards, so these sit outside
    # its predicate, outside the predicate, not outside the gate.
    "teams.list_teams": "Service-layer gate: TeamService.list_teams_detailed(actor_id=...).",
    "teams.list_members": "Service-layer gate: TeamService.list_members_detailed(actor_id=...).",
    "teams.add_member": "Service-layer gate: TeamService.add_member(actor_id=...), owner or admin only.",
    "teams.update_member_role": "Service-layer gate: TeamService.update_member_role(actor_id=...).",
    "teams.remove_member": "Service-layer gate: TeamService.remove_member(actor_id=...).",
    "teams.list_team_visibility": "Service-layer gate: TeamService.list_team_visibility(actor_id=...).",
    "teams.grant_visibility": "Service-layer gate: TeamService.grant_visibility(actor_id=...).",
    "teams.revoke_visibility": "Service-layer gate: TeamService.revoke_visibility(actor_id=...).",
    "teams.describe_entity_visibility": "Service-layer gate: TeamService.describe_entity_visibility(actor_id=...).",
    "teams.set_entity_visibility": "Service-layer gate: TeamService.set_entity_visibility(actor_id=...).",
    "teams.list_restricted_entities": "Service-layer gate: TeamService.list_restricted_entities(actor_id=...).",
    "teams.get_access_matrix": "Service-layer gate: TeamService.build_access_matrix(actor_id=...).",
    "teams.validate_project_teams": "Service-layer gate: TeamService.validate_project(actor_id=...).",
    # Bidder price-entry links. The bidder is a subcontractor with no account,
    # so there is no user to check project access for: the 256-bit token in the
    # path is the capability, stored only as its sha256. Each route resolves the
    # token to exactly one invitation of one package and answers 404 for an
    # unknown token and 410 for a revoked or expired one, with no package data.
    # The payload is built field by field without the buyer's rates, sums or
    # metadata (tests/modules/tendering/test_bid_portal.py asserts on it).
    "tendering.bid_portal_view": (
        "Public by design, the bidder link token is the capability. Returns only the unpriced bill, "
        "the package facts and the bidder's own draft; unknown tokens 404, revoked or expired 410."
    ),
    "tendering.bid_portal_logo": (
        "Public by design, the bidder link token is the capability. Returns only the issuing company's document logo; "
        "unknown tokens 404, revoked or expired 410."
    ),
    "tendering.bid_portal_save_draft": (
        "Public by design, writes only the draft of the one invitation the token resolves to, "
        "after checking every line id belongs to that invitation's package."
    ),
    "tendering.bid_portal_submit": (
        "Public by design, writes the bid of the one invitation the token resolves to through "
        "TenderingService.create_bid/update_bid; a second submit on the same link is refused."
    ),
    "tendering.bid_portal_x84_check": (
        "Public by design, the bidder link token is the capability. Matches an uploaded X84 against the bill "
        "of the token's own package and stores nothing."
    ),
    "tendering.bid_portal_x84_submit": (
        "Public by design, submits the bid of the one invitation the token resolves to through the link's "
        "regular submit path, only when every X84 line fits that package's bill."
    ),
    "tendering.bid_portal_upload_file": (
        "Public by design, stores an offer file for the one invitation the token resolves to; extension, "
        "signature, size and per-firm count are checked."
    ),
    "tendering.bid_portal_remove_file": (
        "Public by design, removes a file the one invitation the token resolves to uploaded itself, only until it "
        "submits; any other id 404."
    ),
    "tendering.bid_portal_decline": (
        "Public by design, records a decline on the one invitation the token resolves to; refused once submitted."
    ),
    "tendering.bid_portal_document": (
        "Public by design, the bidder link token is the capability. Serves a document only when it is attached to "
        "the token's own package and belongs to that package's project; any other id 404."
    ),
    # Tenant phase-model catalogues belong to a tenant, not a project. Every
    # route resolves the row through CatalogueStore.get(tenant, id), which
    # answers 404 for another tenant's id (tests/pg/test_governance_tenant_catalogues.py).
    "project_governance.get_catalogue": "Tenant-scoped row, CatalogueStore.get(tenant, id); other tenants 404.",
    "project_governance.update_catalogue": "Tenant-scoped row, CatalogueStore.update_draft(tenant, id); manage only.",
    "project_governance.validate_catalogue": "Tenant-scoped row, CatalogueStore.get(tenant, id); other tenants 404.",
    "project_governance.publish_catalogue": "Tenant-scoped row, resolved per tenant before publishing; manage only.",
    "project_governance.retire_catalogue": "Tenant-scoped row, resolved per tenant before retiring; manage only.",
    "project_governance.diff_catalogue": "Tenant-scoped row, CatalogueStore.get(tenant, id); other tenants 404.",
    # permits keeps its permit-type catalogues in the same tenant-scoped store (kind ``permit_type``).
    "permits.get_shipped_catalogue": "Shipped catalogue read from the package by id: the same data for every tenant.",
    "permits.get_catalogue": "Tenant-scoped row, resolved through _own_catalogue(store, tenant, id); other tenants 404.",
    "permits.update_catalogue": "Tenant-scoped row, _own_catalogue(store, tenant, id) first; permits.catalogue only.",
    "permits.publish_catalogue": "Tenant-scoped row, _own_catalogue(store, tenant, id) first; permits.catalogue only.",
    "permits.diff_catalogue": "Tenant-scoped row, _own_catalogue(store, tenant, id); other tenants 404.",
}


@pytest.mark.parametrize("module", sorted(ROUTER_HANDLERS))
def test_object_scoped_routes_are_all_pinned(module: str) -> None:
    """Every object-scoped route in an audited module must be accounted for.

    Why: ROUTER_HANDLERS is hand maintained, so without this the guard covers
    whatever somebody remembered to type into it. Reading the decorators back
    out of the router makes a new handler announce itself here on the commit
    that adds it, instead of on the audit that eventually notices it.
    """
    tree = _load_module_ast(module)
    pinned = set(ROUTER_HANDLERS[module])
    unpinned: list[str] = []
    for handler, paths in sorted(_decorated_routes(tree).items()):
        if handler in pinned or f"{module}.{handler}" in _NOT_ROUTER_GATED:
            continue
        if _is_object_scoped(paths):
            unpinned.append(f"    {handler}  ({', '.join(sorted(paths))})")

    assert not unpinned, (
        f"{module}.router has {len(unpinned)} route(s) that address a specific object by id and "
        f"are not covered by the IDOR guard:\n" + "\n".join(unpinned) + "\n\n"
        f"Do one of two things in {Path(__file__).name}:\n"
        f"  1. If the handler resolves the object's owning project and awaits a guard from "
        f"_GUARD_WRAPPERS, add its name to ROUTER_HANDLERS['{module}']. That is the normal case.\n"
        f"  2. If it genuinely must not be project-gated, add '{module}.<handler>' to "
        f"_NOT_ROUTER_GATED with a reason specific to that route.\n"
        f"Do not widen _is_object_scoped to make this pass, that hides the next one too."
    )


def test_exclusions_name_a_live_route() -> None:
    """Every _NOT_ROUTER_GATED entry must still name a real route.

    Why: a stale exclusion is worse than no exclusion. It reads as a reviewed
    decision, and if the handler name is ever reused it pre-approves a route
    nobody looked at.
    """
    stale: list[str] = []
    for key in sorted(_NOT_ROUTER_GATED):
        module, _, handler = key.partition(".")
        assert module in ROUTER_HANDLERS, f"_NOT_ROUTER_GATED entry '{key}' names a module this file does not audit"
        if handler not in _decorated_routes(_load_module_ast(module)):
            stale.append(key)

    assert not stale, (
        f"_NOT_ROUTER_GATED holds {len(stale)} entr(y/ies) that no longer name a route: "
        f"{', '.join(stale)}. Delete the line, the route it excused is gone."
    )
